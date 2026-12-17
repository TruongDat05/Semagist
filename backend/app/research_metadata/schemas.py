"""Descriptive metadata only. Strong IDs identify editions within one namespace."""

import hashlib
import json
import re
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, Field

from backend.app import catalog

GROUPS = json.loads(Path(__file__).with_name("taxonomy.json").read_text())
CODES = {code for group in GROUPS.values() for code in group}


def identifier(prefix, key):
    return prefix + hashlib.sha256(key.encode()).hexdigest()[:32]


class Work(BaseModel):
    work_id: str
    title: str = Field(min_length=1)


class Location(BaseModel):
    url: str
    format: Literal["metadata", "html"] = "metadata"


class Version(BaseModel):
    id: str
    external_id: str
    kind: Literal["preprint", "publication", "aggregate"]
    source_link: Location
    html: Location | None = None


class SourceRecord(BaseModel):
    source: Literal["arxiv", "openalex", "crossref"]
    ids: dict[str, str]


class AccessDecision(BaseModel):
    action: str
    outcome: Literal["allow", "deny", "unknown", "conditional"]
    reason: str
    revision: str = "stem-1"
    evidence: str | None = None
    expires: float | None = None


class ResearchWorkSummary(Work):
    version: Version
    authors: list[str]
    record: SourceRecord
    published: str | None = None
    abstract: str | None = None
    references: list[str] = []
    related: list[str] = []
    cited_by_count: int | None = Field(None, ge=0)
    updated_date: str | None = None
    categories: list[str] = []
    access: dict[str, AccessDecision] = {}


def summary(source, key, kind, url, title, authors, ids, **fields):
    base = re.sub(r"v\d+$", "", key) if source == "arxiv" else key
    return ResearchWorkSummary(
        work_id=identifier("w_", source + ":" + base),
        version=Version(
            id=identifier("v_", source + ":" + key),
            external_id=key,
            kind=kind,
            source_link=Location(url=url),
            html=fields.pop("html", None),
        ),
        record=SourceRecord(source=source, ids=ids),
        title=title.strip(),
        authors=authors,
        **fields,
    )


def doi(value):
    key = re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)",
        "",
        value.strip(),
        flags=re.IGNORECASE,
    ).lower()
    if not re.fullmatch(r"10\.\d{4,9}/[^\s\x00-\x1f]+", key):
        raise ValueError("invalid_doi")
    return key


def crossref(data, expected):
    key = doi(data["DOI"])
    if key != doi(expected):
        raise ValueError("doi_mismatch")
    if not isinstance(data.get("title"), list) or not data["title"]:
        raise ValueError("missing_title")
    authors = [
        a.get("name") or " ".join(filter(None, [a.get("given"), a.get("family")]))
        for a in data.get("author", [])
    ]
    parts = data.get("issued", {}).get("date-parts", [[]])[0]
    ids = {"doi": data["DOI"]}
    for field in ("ISBN", "ISSN", "alternative-id"):
        ids.update({f"{field}:{i}": x for i, x in enumerate(data.get(field, []))})
    return summary(
        "crossref",
        key,
        "publication",
        "https://doi.org/" + quote(key),
        data["title"][0],
        authors,
        ids,
        published="-".join(map(str, parts)) or None,
    )


def openalex(data):
    key = str(data["id"]).split("/")[-1]
    if not re.fullmatch(r"W\d+", key):
        raise ValueError("invalid_openalex_id")
    ids: dict[str, str] = {}
    for k, v in (data.get("ids") or {}).items():
        if isinstance(v, str) and v.strip():
            ids[k] = v.strip()
        elif isinstance(v, list):
            for idx, entry in enumerate(v):
                if isinstance(entry, str) and entry.strip():
                    ids[f"{k}:{idx}"] = entry.strip()
    ids["openalex"] = str(data["id"])
    if isinstance(data.get("doi"), str) and data["doi"].strip():
        ids.setdefault("doi", data["doi"].strip())
    title = (data.get("title") or data.get("display_name") or "").strip()
    if not title:
        raise ValueError("missing_title")
    authors = [
        name.strip()
        for a in (data.get("authorships") or [])
        if isinstance(a, dict)
        and isinstance((a.get("author") or {}).get("display_name"), str)
        and (name := a["author"]["display_name"]).strip()
    ]
    return summary(
        "openalex",
        key,
        "aggregate",
        "https://openalex.org/" + key,
        title,
        authors,
        ids,
        published=data.get("publication_date"),
        references=[r for r in (data.get("referenced_works") or []) if isinstance(r, str)],
        related=[r for r in (data.get("related_works") or []) if isinstance(r, str)],
        cited_by_count=data.get("cited_by_count"),
        updated_date=data.get("updated_date"),
    )


def atom(body):
    papers, _ = catalog.parse_atom(body, metadata=True)
    entries = catalog.ET.fromstring(body).findall(catalog.ATOM + "entry")
    result = {}
    for paper, entry in zip(papers, entries, strict=True):
        ids = {"arxiv": paper.id}
        if publication := entry.findtext(catalog.AX + "doi"):
            ids["doi"] = publication
        html = Location(url=paper.html_url, format="html") if paper.html_url else None
        item = summary(
            "arxiv",
            paper.id,
            "preprint",
            paper.abstract_url,
            paper.title,
            paper.authors,
            ids,
            categories=paper.categories,
            published=paper.published or None,
            abstract=paper.abstract or None,
            html=html,
        )
        result.setdefault(item.version.id, item)
    return list(result.values())
