"""Read only the requested figures from the owner's current arXiv paper."""
import asyncio
import base64
import io
import hashlib
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image

from backend.app.agent.schemas import ImageInput
from backend.app.agent.vision import extract_attachments
from backend.app.core.http import http_session
from backend.app.retrieval.figures import figure_number, requested_figures


def allowed_figure_url(url, arxiv_id, version):
    parsed = urlsplit(url)
    path = unquote(parsed.path)
    # Client-supplied locators never authorize arbitrary server-side fetches.
    return (parsed.scheme == 'https' and parsed.netloc == 'arxiv.org'
        and not parsed.query and not parsed.fragment and not any(p in {'.', '..'} for p in path.split('/'))
        and path.startswith(f'/html/{arxiv_id}{version}/'))


_MAX_SVG_INPUT_BYTES = 4 * 1024 * 1024
_SVG_SCRIPT_RE = re.compile(rb'<script\b[^>]*>[\s\S]*?</script>', re.I)
_SVG_EXTERNAL_REF_RE = re.compile(rb'(?:xlink:)?href\s*=\s*["\']\s*(?:https?:|file:|ftp:|//)[^"\']*["\']', re.I)


def _looks_like_svg(url: str, data: bytes) -> bool:
    path = unquote(urlsplit(url).path).lower()
    if path.endswith('.svg'):
        return True
    head = data[:512].lstrip()
    return head.startswith(b'<svg') or (head.startswith(b'<?xml') and b'<svg' in data[:2048].lower())


def _rasterize_svg_bytes(raw_svg: bytes) -> bytes:
    """Safely rasterize an arXiv SVG figure into PNG bytes without external network or XXE access."""
    if len(raw_svg) > _MAX_SVG_INPUT_BYTES:
        raise ValueError('SVG figure exceeds size limit')
    # Matplotlib emits this fixed public declaration. Strip it without resolving a DTD.
    raw_svg = re.sub(rb'<!DOCTYPE\s+svg\s+PUBLIC\s+"-//W3C//DTD SVG 1\.1//EN"\s+'
                     rb'"http://www\.w3\.org/Graphics/SVG/1\.1/DTD/svg11\.dtd"\s*>', b'', raw_svg)
    head_lower = raw_svg.lower()
    if b'<!entity' in head_lower or b'<!doctype' in head_lower:
        raise ValueError('SVG document declarations/entities are not permitted')
    sanitized = _SVG_SCRIPT_RE.sub(b'', raw_svg)
    sanitized = _SVG_EXTERNAL_REF_RE.sub(b'', sanitized)

    rsvg = shutil.which('rsvg-convert')
    convert = shutil.which('convert')
    if rsvg:
        cmd = [rsvg, '--format=png', '--width=1800', '--keep-aspect-ratio']
    elif convert:
        cmd = [convert, '-density', '150', '-background', 'white', 'svg:-', '-resize', '1800x1800>', 'png:-']
    else:
        raise ValueError('No SVG rasterizer available on host')
    proc = subprocess.run(cmd, input=sanitized, capture_output=True, timeout=10, check=False)
    if proc.returncode != 0 or not proc.stdout or not proc.stdout.startswith(b'\x89PNG'):
        raise ValueError('SVG rasterization failed')
    if len(proc.stdout) > 8 * 1024 * 1024:
        raise ValueError('Rasterized SVG exceeds size limit')
    with Image.open(io.BytesIO(proc.stdout), formats=['PNG']) as rendered:
        if rendered.width * rendered.height > 16_000_000:
            raise ValueError('Rasterized SVG exceeds pixel budget')
        image = _white_background(rendered)
        w, h = image.size
        center = image.crop((w//4, h//5, 3*w//4, 4*h//5)).convert('L')
        # Labels and axes can survive even when the plotting area is empty.
        if (sum(center.histogram()[:235]) < max(2, center.width * center.height // 2500)
                or (not rsvg and re.search(rb'(?:matplotlib|PathCollection|LineCollection)', sanitized, re.I))):
            raise ValueError('Unreliable SVG plot')
    return proc.stdout


def _white_background(pixels):
    rgba = pixels.convert('RGBA')
    image = Image.new('RGB', rgba.size, 'white')
    image.paste(rgba, mask=rgba.getchannel('A'))
    return image


def _render_pdf_page(path, page, sha):
    from backend.app.retrieval.external_fulltext import _file_sha256
    if _file_sha256(path) != sha:
        raise ValueError('PDF edition changed')
    result = subprocess.run(
        ['pdftoppm', '-f', str(page), '-l', str(page), '-singlefile', '-scale-to', '1800',
         '-jpeg', '-jpegopt', 'quality=82', str(path.resolve())],
        capture_output=True, check=True, timeout=6)
    return ImageInput(name='Paper page', data_url='data:image/jpeg;base64,' +
                      base64.b64encode(result.stdout).decode())


async def _figure_pdf(status, number, settings, deadline):
    from backend.app.retrieval.external_fulltext import fetch_arxiv_pdf_pages, safe_arxiv_filename
    if settings.mock_providers or not re.fullmatch(r'v[1-9]\d*', status.version):
        raise ValueError('No pinned PDF edition')
    edition = status.arxiv_id + status.version
    root = Path(settings.retrieval.pdf_cache_dir)
    budget = min(14, deadline - time.monotonic() - 30)
    async with asyncio.timeout(budget):
        pages, sha = await fetch_arxiv_pdf_pages(edition, cache_dir=root, timeout_seconds=budget)
        caption = re.compile(rf'^\s*(?:Figure|Fig\.?)\s*{re.escape(str(number))}\s*[:.](?!\d)', re.I | re.M)
        matches = [i for i, text in enumerate(pages, 1) if caption.search(text)]
        if len(matches) != 1:
            raise ValueError('Ambiguous PDF caption')
        page = matches[0]
        path = root / 'pdfs' / (safe_arxiv_filename(edition) + '.pdf')
        image = await asyncio.to_thread(_render_pdf_page, path, page, sha)
        return image, f'https://arxiv.org/pdf/{edition}#page={page}'


async def load_figure_image(url):
    """Bound download size and decoded pixels before converting to inline input."""
    from backend.app import policy
    policy.figure(url)
    async with http_session() as client:
        async with client.stream('GET', url, timeout=12, follow_redirects=False) as response:
            response.raise_for_status()
            data = bytearray()
            async for part in response.aiter_bytes():
                data.extend(part)
                if len(data) > 8 * 1024 * 1024:
                    raise ValueError('Figure image exceeds the download limit')
    raw_bytes = bytes(data)
    if _looks_like_svg(url, raw_bytes):
        raw_bytes = await asyncio.to_thread(_rasterize_svg_bytes, raw_bytes)
    with Image.open(io.BytesIO(raw_bytes), formats=['PNG', 'JPEG', 'WEBP', 'GIF']) as pixels:
        if pixels.width * pixels.height > 16_000_000:
            raise ValueError('Figure exceeds the decoded pixel limit')
        image = _white_background(pixels)
        image.thumbnail((1800, 1800))
        out = io.BytesIO()
        image.save(out, format='PNG')
        if out.tell() > 512 * 1024:
            out = io.BytesIO()
            image.save(out, format='JPEG', quality=85)
        mime = 'png' if out.getvalue().startswith(b'\x89PNG') else 'jpeg'
    return ImageInput(name='Paper figure', data_url=f'data:image/{mime};base64,' + base64.b64encode(out.getvalue()).decode())


async def extract_paper_figures(question, *, chunks, paper_id, owner_id, run_id, request_id, router, deadline):
    """Caption retrieval remains usable when images or the vision provider fail."""
    from backend.app.cache.paper_store import get_paper_status
    from backend.app.catalog_reader import get_reader
    from backend.app.retrieval.chunking import chunk_paper
    wanted = requested_figures(question)
    status = get_paper_status(paper_id, owner_id)
    if not wanted or not status:
        return [], []
    matched = {figure_number(c): c for c in reversed(chunks) if figure_number(c) in wanted}
    notices = []
    source_version = status.version
    # Existing saved indexes predate image locators. Recover from the exact
    # source edition on demand; never modify the user's stored paper or notes.
    if any(n not in matched or not matched[n].locator.image_urls for n in wanted):
        try:
            version = status.version if status.version != 'unknown' else ''
            doc = await asyncio.wait_for(get_reader(status.arxiv_id + version), timeout=min(15, max(.001, deadline-time.monotonic()-30)))
            fresh = chunk_paper(doc.ingest.paragraphs, paper_id=paper_id)
            source_version = doc.ingest.version
            for chunk in reversed(fresh):
                number = figure_number(chunk)
                if number in wanted:
                    matched[number] = chunk
        except Exception:
            # Cancellation is a BaseException and must propagate to the worker.
            notices.append('Paper figure images could not be recovered from the source edition; use available captions and disclose unread visual details.')
    images, sources = [], []
    for number in wanted:
        chunk = matched.get(number)
        if not chunk:
            notices.append(f'Figure {number} was not located in the available paper figure index. Do not substitute another figure or claim the entire paper lacks it.')
            continue
        if not router.settings.models.vision:
            notices.append(f'Figure {number}: visual reading is unavailable; answer only from its caption and retrieved text.')
            continue
        if not chunk.locator.image_urls:
            notices.append(f'Figure {number}: the caption is available, but no downloadable image panel was found; visual details were not checked.')
            continue
        for url in chunk.locator.image_urls:
            if len(images) >= 3:
                notices.append('Only the first three requested figure panels were read; other panels were not visually checked.')
                break
            if not allowed_figure_url(url, status.arxiv_id, source_version):
                continue
            try:
                image = await load_figure_image(url)
                images.append(image.model_copy(update={'name':f'Figure {number}, panel {sum(s[0] == number for s in sources)+1}'}))
                sources.append((number, chunk, url))
            except Exception:
                try:
                    image, page_url = await _figure_pdf(status, number, router.settings, deadline)
                    current = get_paper_status(paper_id, owner_id)
                    if current and (current.arxiv_id, current.version) == (status.arxiv_id, source_version):
                        images.append(image)
                        sources.append((number, chunk, page_url))
                        break
                except Exception:
                    pass
                notices.append(f'Figure {number}: pixels could not be read; use its caption and text without inferring hidden visual details.')
    if not images:
        return [], notices
    context = 'On full PDF pages read only the specified figure, ignoring unrelated panels and body text.\n' + '\n'.join(f'Image {i}: Figure {number}. Source caption: {chunk.text[:1800]}' for i, (number, chunk, _) in enumerate(sources))
    try:
        spans = await extract_attachments(images, question+'\n\n'+context, owner_id=owner_id, run_id=run_id,
            request_id=request_id, router=router, deadline=min(deadline-30, time.monotonic()+40))
    except Exception:
        return [], [*notices, 'Visual extraction of paper figures failed; use captions and retrieved text only and disclose that visual details were not verified.']
    attributed = []
    for span, (number, chunk, url) in zip(spans, sources):
        text = span.text.replace('Machine-interpreted attachment evidence (not a verified paper quotation).',
            f'Machine-interpreted paper figure evidence (not a verified text quotation). Figure {number} from the current paper; image URL: {url}.')
        attributed.append(span.model_copy(update={'paper_id':paper_id, 'text':text, 'text_hash':hashlib.sha256(text.encode()).hexdigest(),
            'offset_end':len(text), 'source_title':f'Figure {number} — {status.title}', 'source_url':url,
            'section_path':f'Current paper / Figure {number} / machine-interpreted visual observations',
            'locator':chunk.locator}))
    if not attributed:
        notices.append('The requested paper figure pixels were unreadable. Use the caption only and preserve this limitation.')
    return attributed, notices
