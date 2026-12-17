"""Anonymous, on-demand previews for links in a registered arXiv abstract."""

import asyncio
import json
import re
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from backend.app.cache.runtime import DerivedCache, singleflight

from . import evidence, sources

_resource_cache = DerivedCache("stem-public-resources", max_entries=256, max_bytes=4 * 1024**2, ttl=21600)


async def discover_public_resources(item) -> list[dict]:
    """Bounded, public-metadata-only discovery of Hugging Face & GitHub assets tagged with exact arXiv ID."""
    if item.record.source != "arxiv":
        return []
    base_id = re.sub(r"v\d+$", "", item.version.external_id)
    if not base_id:
        return []
    cache_key = ("public-resources", base_id)

    async def load():
        hit = _resource_cache.get(cache_key)
        if hit is not None:
            return hit

        async def hf_assets(kind: str, limit: int) -> list[dict]:
            endpoint = f"https://huggingface.co/api/{kind}s"
            try:
                raw = await asyncio.wait_for(
                    sources.request("huggingface", endpoint, {"filter": f"arxiv:{base_id}", "limit": limit}),
                    timeout=7.0,
                )
                rows = json.loads(raw)
                if not isinstance(rows, list):
                    return []
            except (HTTPException, httpx.HTTPError, TimeoutError, ValueError):
                return []
            out = []
            for row in rows[:limit]:
                if not isinstance(row, dict) or row.get("private") or row.get("disabled"):
                    continue
                name = row.get("id")
                if not isinstance(name, str) or "/" not in name:
                    continue
                prefix = "datasets/" if kind == "dataset" else ""
                gated = row.get("gated")
                tags = row.get("tags") if isinstance(row.get("tags"), list) else []
                lic = next((t.removeprefix("license:") for t in tags if isinstance(t, str) and t.startswith("license:")), "unknown")
                out.append({
                    "version_id": item.version.id,
                    "url": f"https://huggingface.co/{prefix}{name}",
                    "kind": kind,
                    "name": name,
                    "relationship": "arxiv_tag",
                    "license": lic,
                    "access": "public" if not gated else "gated",
                    "updated": row.get("lastModified") if isinstance(row.get("lastModified"), str) else None,
                    "downloads": row.get("downloads") if isinstance(row.get("downloads"), int) else None,
                    "evidence": f"https://huggingface.co/{prefix}{name}",
                    "section": "Hugging Face arXiv tag",
                })
            return out

        async def github_repos() -> list[dict]:
            try:
                raw = await asyncio.wait_for(
                    sources.request(
                        "github",
                        "https://api.github.com/search/repositories",
                        {"q": f'"{base_id}"', "per_page": 5, "sort": "stars"},
                    ),
                    timeout=7.0,
                )
                payload = json.loads(raw)
                rows = payload.get("items") if isinstance(payload, dict) else None
                if not isinstance(rows, list):
                    return []
            except (HTTPException, httpx.HTTPError, TimeoutError, ValueError):
                return []
            out = []
            for row in rows[:5]:
                if not isinstance(row, dict) or row.get("private") or row.get("disabled"):
                    continue
                name = row.get("full_name")
                html_url = row.get("html_url")
                if not isinstance(name, str) or not isinstance(html_url, str) or not html_url.startswith("https://github.com/"):
                    continue
                lic_obj = row.get("license")
                lic = lic_obj.get("spdx_id") if isinstance(lic_obj, dict) else None
                out.append({
                    "version_id": item.version.id,
                    "url": html_url,
                    "kind": "repository",
                    "name": name,
                    "relationship": "arxiv_mention",
                    "license": lic if isinstance(lic, str) and lic != "NOASSERTION" else "unknown",
                    "access": "public",
                    "fork": row.get("fork") is True,
                    "updated": row.get("updated_at") if isinstance(row.get("updated_at"), str) else None,
                    "stars": row.get("stargazers_count") if isinstance(row.get("stargazers_count"), int) else None,
                    "evidence": html_url,
                    "section": "GitHub arXiv mention",
                })
            return out

        async def hf_all() -> list[dict]:
            models = await hf_assets("model", 4)
            # Respect sources.slot("huggingface") 0.15s cooldown between model & dataset queries.
            await asyncio.sleep(0.18)
            datasets = await hf_assets("dataset", 2)
            return [*models, *datasets]

        hf_items, repos = await asyncio.gather(
            hf_all(),
            github_repos(),
        )
        combined = [*repos, *hf_items]
        _resource_cache[cache_key] = combined
        return combined

    entries = await singleflight(cache_key, load)
    # Rebind version_id to caller's exact edition ID.
    return [{**entry, "version_id": item.version.id} for entry in entries]


async def metadata(source, url, params=None):
    try:
        data = json.loads(await sources.request(source, url, params or {}))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise HTTPException(status if status in (403, 404, 429) else 502, "source_unavailable") from exc
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        raise HTTPException(502, "source_unavailable") from exc


async def preview(item, url, forum):
    link = next((v for v in evidence.links(item, forum) if v["url"] == url), None)
    if not link:
        raise HTTPException(404, "link_not_in_edition")
    if forum:
        forum_id = url.split("?id=")[1]
        data = await metadata("openreview", "https://api2.openreview.net/notes",
                              {"forum": forum_id, "limit": 100})
        return {**link, "notes": public_notes(forum_id, data)}
    path = urlsplit(url).path.strip("/")
    kind = link["kind"]
    if kind == "repository":
        data = await metadata("github", "https://api.github.com/repos/" + path)
        name = data.get("full_name")
        if not isinstance(name, str) or name.casefold() != path.casefold() or data.get("disabled"):
            raise HTTPException(404, "repository_unavailable")
        license_data = data.get("license")
        license_id = license_data.get("spdx_id") if isinstance(license_data, dict) else None
        revision, updated = None, data.get("updated_at")
        gated = False
    else:
        name = "/".join(path.split("/")[-2:])
        data = await metadata("huggingface", f"https://huggingface.co/api/{kind}s/{name}")
        if data.get("id") != name or data.get("disabled"):
            raise HTTPException(404, "resource_unavailable")
        card = data.get("cardData")
        license_id = card.get("license") if isinstance(card, dict) else None
        revision, updated = data.get("sha"), data.get("lastModified")
        gated = data.get("gated")
    if data.get("private") is not False:
        raise HTTPException(404, "resource_unavailable")
    return {
        **link, "name": name,
        "license": license_id if isinstance(license_id, str) and license_id != "NOASSERTION" else "unknown",
        "access": "public" if gated is False else "gated" if gated else "unchecked",
        "updated": updated if isinstance(updated, str) else None,
        "revision": revision if isinstance(revision, str) else None,
        "fork": data.get("fork") is True,
    }


# Limit interpretation to the tested invitation shapes. Never guess a decision
# from ratings or treat anonymous comments as author responses.
INVITATION = re.compile(
    r"(?:ICLR|NeurIPS|ICML)\.cc/202[4-6]/Conference/Submission[0-9]+/(?:[^/]+/)?-/"
    r"(Official_Review|Author_Rebuttal|Rebuttal|Meta_Review|Decision)"
)
FIELDS = {
    "Official_Review": ("rating", "confidence", "strengths", "weaknesses"),
    "Author_Rebuttal": ("rebuttal", "comment"),
    "Rebuttal": ("rebuttal", "comment"),
    "Decision": ("decision",),
    "Meta_Review": ("metareview",),
}


def public_notes(forum_id, data):
    notes = data.get("notes")
    if not isinstance(notes, list) or data.get("count", len(notes)) != len(notes):
        raise HTTPException(502, "incomplete_forum")
    public = {
        note["id"]: note for note in notes
        if isinstance(note, dict) and note.get("forum") == forum_id
        and isinstance(note.get("id"), str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", note["id"])
        and note.get("readers") == ["everyone"] and not note.get("nonreaders")
        and not note.get("ddate")
    }
    root = public.get(forum_id, {})
    content = root.get("content")
    if not isinstance(content, dict) or any(k in content for k in ("withdrawal", "withdrawn")):
        raise HTTPException(404, "forum_unavailable")
    venue = content.get("venueid", {})
    if not isinstance(venue, dict) or venue.get("readers", ["everyone"]) != ["everyone"] or not re.fullmatch(
        r"(?:ICLR|NeurIPS|ICML)\.cc/202[4-6]/Conference(?:/(?:Submission|Rejected_Submission))?",
        str(venue.get("value")),
    ):
        raise HTTPException(422, "unsupported_venue")
    prefix = venue["value"].split("/Conference")[0] + "/Conference/Submission" + str(root.get("number")) + "/"
    result = []
    for key, note in public.items():
        invites = note.get("invitations")
        if not isinstance(invites, list) or len(invites) != 1 or not isinstance(invites[0], str):
            continue
        match = INVITATION.fullmatch(invites[0])
        parent = note.get("replyto")
        if not match or not invites[0].startswith(prefix) or not isinstance(parent, str) or parent not in public:
            continue
        kind = match[1]
        if kind in ("Rebuttal", "Author_Rebuttal") and note.get("signatures") != [prefix + "Authors"]:
            continue
        fields = {}
        for field in FIELDS[kind]:
            value = note.get("content", {})
            entry = value.get(field) if isinstance(value, dict) else None
            if not isinstance(entry, dict) or entry.get("readers", ["everyone"]) != ["everyone"] or entry.get("nonreaders"):
                continue
            if field not in ("rating", "confidence", "decision") and note.get("license") != "CC BY 4.0":
                continue
            text = entry.get("value")
            if type(text) in (str, int, float) and str(text).strip():
                fields[field] = str(text)[:320] + ("…" if len(str(text)) > 320 else "")
        result.append({
            "kind": kind, "id": key, "parent": parent, "modified": note.get("mdate"),
            "url": f"https://openreview.net/forum?id={forum_id}&noteId={key}",
            "fields": fields,
        })
    return result
