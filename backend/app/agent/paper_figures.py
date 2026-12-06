"""Read only the requested figures from the owner's current arXiv paper."""
import asyncio
import base64
import io
import hashlib
import time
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


async def load_figure_image(url):
    """Bound download size and decoded pixels before converting to inline input."""
    async with http_session() as client:
        async with client.stream('GET', url, timeout=12, follow_redirects=False) as response:
            response.raise_for_status()
            data = bytearray()
            async for part in response.aiter_bytes():
                data.extend(part)
                if len(data) > 8 * 1024 * 1024:
                    raise ValueError('Figure image exceeds the download limit')
    with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'WEBP', 'GIF']) as pixels:
        if pixels.width * pixels.height > 16_000_000:
            raise ValueError('Figure exceeds the decoded pixel limit')
        image = pixels.convert('RGB')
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
                notices.append(f'Figure {number}: pixels could not be read; use its caption and text without inferring hidden visual details.')
    if not images:
        return [], notices
    context = '\n'.join(f'Image {i}: Figure {number}. Source caption: {chunk.text[:1800]}' for i, (number, chunk, _) in enumerate(sources))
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
