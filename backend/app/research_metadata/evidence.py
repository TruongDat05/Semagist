"""Deterministic source excerpts and explicit links. No model or external retrieval."""

import re
from hashlib import sha256
from urllib.parse import quote, urlsplit


def digest(text):
    return sha256(text.encode()).hexdigest()


def overview(item, doc=None):
    evidence = []

    def add(section, anchor, text, url, parser, artifact):
        evidence.append(
            {
                "version_id": item.version.id,
                "section": section,
                "anchor": anchor,
                "text": text,
                "start": 0,
                "end": len(text),
                "url": url,
                "parser": parser,
                "artifact_hash": artifact,
                "span_hash": digest(text),
            }
        )

    if doc:
        artifact = digest(doc.content_html)
        seen = set()
        for p in doc.ingest.paragraphs:
            if p.section_id in seen or not p.text.strip() or len(p.text) > 2400:
                continue
            anchor = p.locator.element_id if p.locator else None
            if not anchor:
                continue
            # Reader prefixes source IDs and synthesizes missing paragraph IDs.
            url = item.version.html.url if item.version.html else doc.paper.html_url
            if not re.fullmatch(r"pl-paragraph-\d+", anchor):
                url += "#" + quote(anchor.removeprefix("pl-"), safe="")
            add(
                p.section_path,
                anchor,
                p.text,
                url,
                doc.ingest.parser_version,
                artifact,
            )
            seen.add(p.section_id)
            if len(seen) == 8:
                break
    coverage = "selected_sections" if evidence else "metadata_only"
    if not evidence and item.abstract and item.record.source == "arxiv":
        add(
            "Abstract",
            "abstract",
            item.abstract,
            item.version.source_link.url,
            "atom-1",
            digest(item.abstract),
        )
        coverage = "abstract_only"
    return {
        "coverage": coverage,
        "mode": "source_excerpts",
        "evidence": evidence,
        "claims": [],
        "generated": False,
    }


def links(item, forums):
    if item.record.source != "arxiv":
        return []
    result = {}
    for raw in re.findall(r'https?://[^\s<>"\\]+', item.abstract or ""):
        url = raw.rstrip(".,;:)]}")
        if url.startswith("http://"):
            url = "https://" + url[7:]
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.fragment:
            continue
        if forums:
            if not re.fullmatch(
                r"https://openreview\.net/forum\?id=[A-Za-z0-9_-]{1,128}", url
            ):
                continue
            kind = "forum"
        else:
            if parts.query or parts.netloc not in ("github.com", "huggingface.co"):
                continue
            path = [p for p in parts.path.strip("/").split("/") if p]
            if parts.netloc == "github.com" and len(path) >= 2:
                # Normalize repo subpaths (/tree/main, /blob/..., .git) to the repository root.
                if len(path) == 2 or path[2] in ("tree", "blob", "releases", "issues", "wiki"):
                    path = [path[0], path[1].removesuffix(".git")]
            url = f"https://{parts.netloc}/{'/'.join(path)}"
            kind = "repository" if parts.netloc == "github.com" else "model"
            if (
                parts.netloc == "huggingface.co"
                and len(path) == 3
                and path[0] in ("datasets", "spaces")
            ):
                kind = "dataset" if path.pop(0) == "datasets" else "space"
            if len(path) != 2 or not all(
                re.fullmatch(r"[a-zA-Z0-9_-][\w.-]{0,99}", p, re.ASCII) for p in path
            ):
                continue
            if path[0].lower() in (
                "settings",
                "login",
                "logout",
                "organizations",
                "admin",
                "account",
                "users",
                "new",
                "apps",
                "features",
                "topics",
                "search",
            ):
                continue
        result[url] = {
            "version_id": item.version.id,
            "url": url,
            "kind": kind,
            "relationship": "unverified",
            "license": "unknown",
            "access": "unchecked",
            "evidence": item.version.source_link.url,
            "section": "Abstract",
        }
    return list(result.values())
