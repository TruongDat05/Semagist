"""Owner-scoped per-paper Notion/GoodNotes-style notebook endpoints."""

from datetime import datetime, timezone
import json
import math
import re
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.catalog import ID_PATTERN
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import get_current_user
from backend.app.core.notebook_limits import NOTEBOOK_LIMITS

router = APIRouter(prefix="/notebooks", tags=["notebooks"])

NotebookBlockType = Literal[
    "paragraph",
    "heading1",
    "heading2",
    "heading3",
    "bullet",
    "numbered",
    "todo",
    "quote",
    "callout",
    "code",
    "math",
    "image",
    "sketch",
    "divider",
]

NotebookColorKey = Literal[
    "default",
    "gray",
    "brown",
    "orange",
    "yellow",
    "green",
    "blue",
    "purple",
    "pink",
    "red",
]
_VALID_NOTEBOOK_COLORS = {
    "default",
    "gray",
    "brown",
    "orange",
    "yellow",
    "green",
    "blue",
    "purple",
    "pink",
    "red",
}

MAX_PAPER_KEY_LEN = 64
MAX_TITLE_LEN = 400
MAX_URL_LEN = 512
MAX_BLOCKS = 300
MAX_BLOCK_TEXT_LEN = 8000
MAX_CAPTION_LEN = 400
MAX_IMAGE_DATA_URL_LEN = 1_200_000
MAX_TOTAL_PAYLOAD_BYTES = 2_500_000
MAX_SKETCH_STROKES = 120
MAX_SKETCH_POINTS = 1024
NOTEBOOK_WRITES_PER_MINUTE = 120

_IMAGE_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")
_ALLOWED_ARXIV_IMAGE_HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "static.arxiv.org", "export.arxiv.org"})
_COLOR_RE = re.compile(r"^(currentColor|#[0-9a-fA-F]{3,8})$")


def _ensure_table() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_notebooks (
            owner_id TEXT NOT NULL,
            paper_key TEXT NOT NULL,
            paper_title TEXT NOT NULL DEFAULT '',
            canonical_url TEXT NOT NULL DEFAULT '',
            blocks_json TEXT NOT NULL DEFAULT '[]',
            preview_text TEXT NOT NULL DEFAULT '',
            block_count INTEGER NOT NULL DEFAULT 0,
            has_images INTEGER NOT NULL DEFAULT 0,
            has_sketches INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (owner_id, paper_key)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_paper_notebooks_owner_updated ON paper_notebooks(owner_id, updated_at DESC)"
    )


def _validate_paper_key(value: str) -> str:
    if not isinstance(value, str) or value != value.strip() or not value or len(value) > MAX_PAPER_KEY_LEN:
        raise HTTPException(status_code=422, detail="Invalid arXiv paper identifier.")
    if not re.fullmatch(ID_PATTERN, value):
        raise HTTPException(status_code=422, detail="Invalid arXiv paper identifier.")
    return value


def _canonical_arxiv_url(paper_key: str) -> str:
    return f"https://arxiv.org/html/{paper_key}"


def _lookup_paper_metadata(conn, paper_key: str, owner: str) -> tuple[str, str]:
    base_id = re.sub(r"v\d+$", "", paper_key)
    row = conn.execute(
        """
        SELECT title, canonical_url
        FROM papers
        WHERE owner_id = ? AND ((arxiv_id || version) = ?
           OR arxiv_id = ?
           OR paper_id = ?)
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (owner, paper_key, base_id, paper_key),
    ).fetchone()
    if row:
        return (row["title"] or "", row["canonical_url"] or _canonical_arxiv_url(paper_key))
    return ("", _canonical_arxiv_url(paper_key))


class SketchStrokeIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    color: str = Field(default="currentColor", max_length=24)
    width: float = Field(default=2.2, ge=0.5, le=18.0)
    points: list[list[float]] = Field(default_factory=list, max_length=MAX_SKETCH_POINTS)

    @field_validator("color")
    @classmethod
    def check_color(cls, value: str) -> str:
        cleaned = (value or "currentColor").strip()
        return cleaned if _COLOR_RE.fullmatch(cleaned) else "currentColor"

    @field_validator("points")
    @classmethod
    def check_points(cls, value: list[list[float]]) -> list[list[float]]:
        clean: list[list[float]] = []
        for pt in value:
            if not isinstance(pt, list) or len(pt) != 2:
                raise ValueError("Invalid sketch point.")
            x, y = float(pt[0]), float(pt[1])
            if not (math.isfinite(x) and math.isfinite(y)) or not (-0.1 <= x <= 1.1 and -0.1 <= y <= 1.1):
                raise ValueError("Sketch coordinate out of range.")
            clean.append([round(x, 5), round(y, 5)])
        return clean


class NotebookBlockIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=64)
    type: NotebookBlockType = "paragraph"
    text: str = Field(default="", max_length=MAX_BLOCK_TEXT_LEN)
    checked: bool = False
    indent: int = Field(default=0, ge=0, le=2)
    imageUrl: str = Field(default="", max_length=MAX_IMAGE_DATA_URL_LEN)
    caption: str = Field(default="", max_length=MAX_CAPTION_LEN)
    sketchBg: Literal["blank", "dots", "grid"] = "dots"
    strokes: list[SketchStrokeIn] = Field(default_factory=list, max_length=MAX_SKETCH_STROKES)
    textColor: NotebookColorKey = "default"
    bgColor: NotebookColorKey = "default"

    @field_validator("textColor", "bgColor", mode="before")
    @classmethod
    def check_block_color(cls, value: object) -> str:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned in _VALID_NOTEBOOK_COLORS:
                return cleaned
        return "default"

    @field_validator("imageUrl")
    @classmethod
    def check_image_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            return ""
        if _IMAGE_DATA_URL_RE.fullmatch(cleaned):
            return cleaned
        parsed = urlsplit(cleaned)
        if parsed.scheme == "https" and parsed.netloc in _ALLOWED_ARXIV_IMAGE_HOSTS and len(cleaned) <= MAX_URL_LEN:
            return cleaned
        raise ValueError("Only PNG, JPEG, or WebP data URLs or verified arXiv image URLs are supported.")


class NotebookPutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_title: str = Field(default="", max_length=MAX_TITLE_LEN)
    canonical_url: str = Field(default="", max_length=MAX_URL_LEN)
    blocks: list[NotebookBlockIn] = Field(default_factory=list, max_length=MAX_BLOCKS)


class NotebookOut(BaseModel):
    paper_key: str
    paper_title: str
    canonical_url: str
    blocks: list[dict]
    annotation_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class NotebookSummaryOut(BaseModel):
    paper_key: str
    paper_title: str
    canonical_url: str
    preview_text: str
    block_count: int
    annotation_count: int
    has_images: bool
    has_sketches: bool
    updated_at: str


def _is_meaningful_block(block: NotebookBlockIn) -> bool:
    if block.type == "divider":
        return True
    if block.type == "image":
        return bool(block.imageUrl)
    if block.type == "sketch":
        return len(block.strokes) > 0
    return bool(block.text.strip())


def _summarize_blocks(blocks: list[NotebookBlockIn]) -> tuple[str, int, bool, bool]:
    meaningful = [b for b in blocks if _is_meaningful_block(b)]
    preview_parts: list[str] = []
    has_images = False
    has_sketches = False
    for b in meaningful:
        if b.type == "image":
            has_images = True
            if b.caption.strip() and len(preview_parts) < 2:
                preview_parts.append(b.caption.strip())
        elif b.type == "sketch":
            has_sketches = True
            if b.caption.strip() and len(preview_parts) < 2:
                preview_parts.append(b.caption.strip())
        elif b.text.strip() and len(preview_parts) < 2:
            preview_parts.append(b.text.strip().splitlines()[0])
    preview = " · ".join(preview_parts)[:180]
    if not preview and meaningful:
        if has_images:
            preview = "Image note"
        elif has_sketches:
            preview = "Hand-drawn sketch note"
    return preview, len(meaningful), has_images, has_sketches


@router.get("", response_model=list[NotebookSummaryOut])
def list_notebooks(owner: str = Depends(get_current_user)) -> list[NotebookSummaryOut]:
    """List every paper where the caller has notebook content or annotations."""
    _ensure_table()
    conn = get_connection()
    nb_rows = conn.execute(
        """
        SELECT paper_key, paper_title, canonical_url, preview_text,
               block_count, has_images, has_sketches, updated_at
        FROM paper_notebooks
        WHERE owner_id = ? AND block_count > 0
        """,
        (owner,),
    ).fetchall()
    ann_rows = conn.execute(
        """
        SELECT paper_key,
               COUNT(*) AS ann_count,
               MAX(updated_at) AS last_ann_at,
               MAX(CASE WHEN kind IN ('area', 'ink') THEN 1 ELSE 0 END) AS has_spatial,
               MAX(CASE WHEN body != '' THEN body ELSE quote END) AS sample_text
        FROM annotations
        WHERE owner_id = ?
        GROUP BY paper_key
        """,
        (owner,),
    ).fetchall()

    merged: dict[str, dict] = {}
    for row in nb_rows:
        key = row["paper_key"]
        merged[key] = {
            "paper_key": key,
            "paper_title": row["paper_title"] or "",
            "canonical_url": row["canonical_url"] or "",
            "preview_text": row["preview_text"] or "",
            "block_count": int(row["block_count"] or 0),
            "annotation_count": 0,
            "has_images": bool(row["has_images"]),
            "has_sketches": bool(row["has_sketches"]),
            "updated_at": row["updated_at"],
        }

    for row in ann_rows:
        key = row["paper_key"]
        ann_count = int(row["ann_count"] or 0)
        if ann_count <= 0:
            continue
        if key in merged:
            merged[key]["annotation_count"] = ann_count
            if row["last_ann_at"] and row["last_ann_at"] > merged[key]["updated_at"]:
                merged[key]["updated_at"] = row["last_ann_at"]
            if row["has_spatial"]:
                merged[key]["has_sketches"] = True
        else:
            sample = (row["sample_text"] or "").strip().splitlines()[0] if row["sample_text"] else ""
            merged[key] = {
                "paper_key": key,
                "paper_title": "",
                "canonical_url": "",
                "preview_text": sample[:180] or f"{ann_count} paper highlights",
                "block_count": 0,
                "annotation_count": ann_count,
                "has_images": False,
                "has_sketches": bool(row["has_spatial"]),
                "updated_at": row["last_ann_at"] or datetime.now(timezone.utc).isoformat(),
            }

    results: list[NotebookSummaryOut] = []
    for item in merged.values():
        if not item["paper_title"] or not item["canonical_url"]:
            db_title, db_url = _lookup_paper_metadata(conn, item["paper_key"], owner)
            if not item["paper_title"]:
                item["paper_title"] = db_title or f"arXiv:{item['paper_key']}"
            if not item["canonical_url"]:
                item["canonical_url"] = db_url
        results.append(NotebookSummaryOut(**item))

    results.sort(key=lambda r: r.updated_at, reverse=True)
    return results


@router.get("/{paper_key}", response_model=NotebookOut)
def get_notebook(paper_key: str, owner: str = Depends(get_current_user)) -> NotebookOut:
    """Return the Notion/GoodNotes notebook page for a single paper."""
    key = _validate_paper_key(paper_key)
    _ensure_table()
    conn = get_connection()
    row = conn.execute(
        """
        SELECT paper_key, paper_title, canonical_url, blocks_json, created_at, updated_at
        FROM paper_notebooks
        WHERE owner_id = ? AND paper_key = ?
        """,
        (owner, key),
    ).fetchone()
    ann_count = conn.execute(
        "SELECT COUNT(*) FROM annotations WHERE owner_id = ? AND paper_key = ?",
        (owner, key),
    ).fetchone()[0]

    db_title, db_url = _lookup_paper_metadata(conn, key, owner)
    if not row:
        return NotebookOut(
            paper_key=key,
            paper_title=db_title or f"arXiv:{key}",
            canonical_url=db_url,
            blocks=[],
            annotation_count=int(ann_count or 0),
        )

    try:
        blocks = json.loads(row["blocks_json"] or "[]")
        if not isinstance(blocks, list):
            blocks = []
    except Exception:
        blocks = []

    return NotebookOut(
        paper_key=key,
        paper_title=row["paper_title"] or db_title or f"arXiv:{key}",
        canonical_url=row["canonical_url"] or db_url,
        blocks=blocks,
        annotation_count=int(ann_count or 0),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.put("/{paper_key}", response_model=NotebookOut)
def save_notebook(
    paper_key: str,
    payload: NotebookPutIn,
    owner: str = Depends(get_current_user),
) -> NotebookOut:
    """Create or replace the owner's notebook blocks for a single paper."""
    key = _validate_paper_key(paper_key)
    _ensure_table()
    now = datetime.now(timezone.utc).isoformat()
    preview_text, block_count, has_images, has_sketches = _summarize_blocks(payload.blocks)

    serialized_blocks = [b.model_dump() for b in payload.blocks]
    blocks_json = json.dumps(serialized_blocks, separators=(",", ":"))
    if len(blocks_json.encode("utf-8")) > MAX_TOTAL_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Notebook content exceeds the 2.5 MB per-paper limit. Remove or compress an image.",
        )

    with transaction() as conn:
        from backend.app.credits import plan_status
        from backend.app.routes.accounts import throttle_in_transaction
        current = conn.execute(
            'SELECT created_at, LENGTH(CAST(blocks_json AS BLOB)) AS bytes FROM paper_notebooks WHERE owner_id=? AND paper_key=?',
            (owner, key),
        ).fetchone()
        if block_count:
            throttle_in_transaction(conn, 'notebook-write:' + owner, NOTEBOOK_WRITES_PER_MINUTE, 60)
            if current is None:
                plan = plan_status(owner, conn)['plan']
                limit = NOTEBOOK_LIMITS.get(plan, NOTEBOOK_LIMITS['free'])
                count = conn.execute('SELECT COUNT(*) FROM paper_notebooks WHERE owner_id=?', (owner,)).fetchone()[0]
                if count >= limit:
                    raise HTTPException(409, {'code': 'NOTEBOOK_COUNT_LIMIT',
                        'message': f'Your current plan allows {limit} notebooks. Existing notebooks remain available.'})
            # Leave deletion and size reductions usable when disk space is low.
            if current is None or len(blocks_json.encode('utf-8')) > current['bytes']:
                from backend.app.core.capacity import ensure_work_capacity
                ensure_work_capacity()
        ann_count = conn.execute(
            "SELECT COUNT(*) FROM annotations WHERE owner_id = ? AND paper_key = ?",
            (owner, key),
        ).fetchone()[0]
        db_title, db_url = _lookup_paper_metadata(conn, key, owner)
        title = payload.paper_title.strip() or db_title or f"arXiv:{key}"
        canonical = payload.canonical_url.strip() or db_url

        if block_count == 0:
            conn.execute(
                "DELETE FROM paper_notebooks WHERE owner_id = ? AND paper_key = ?",
                (owner, key),
            )
            return NotebookOut(
                paper_key=key,
                paper_title=title,
                canonical_url=canonical,
                blocks=[],
                annotation_count=int(ann_count or 0),
            )

        created_at = current["created_at"] if current else now
        conn.execute(
            """
            INSERT INTO paper_notebooks (
                owner_id, paper_key, paper_title, canonical_url, blocks_json,
                preview_text, block_count, has_images, has_sketches, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_id, paper_key) DO UPDATE SET
                paper_title = CASE WHEN excluded.paper_title != '' THEN excluded.paper_title ELSE paper_notebooks.paper_title END,
                canonical_url = CASE WHEN excluded.canonical_url != '' THEN excluded.canonical_url ELSE paper_notebooks.canonical_url END,
                blocks_json = excluded.blocks_json,
                preview_text = excluded.preview_text,
                block_count = excluded.block_count,
                has_images = excluded.has_images,
                has_sketches = excluded.has_sketches,
                updated_at = excluded.updated_at
            """,
            (
                owner,
                key,
                title,
                canonical,
                blocks_json,
                preview_text,
                block_count,
                int(has_images),
                int(has_sketches),
                created_at,
                now,
            ),
        )

    return NotebookOut(
        paper_key=key,
        paper_title=title,
        canonical_url=canonical,
        blocks=serialized_blocks,
        annotation_count=int(ann_count or 0),
        created_at=created_at,
        updated_at=now,
    )


@router.delete("/{paper_key}")
def delete_notebook(paper_key: str, owner: str = Depends(get_current_user)) -> dict[str, str]:
    """Delete the owner's notebook document and associated notes for a single paper."""
    key = _validate_paper_key(paper_key)
    _ensure_table()
    with transaction() as conn:
        conn.execute(
            "DELETE FROM paper_notebooks WHERE owner_id = ? AND paper_key = ?",
            (owner, key),
        )
        conn.execute(
            "DELETE FROM annotations WHERE owner_id = ? AND paper_key = ?",
            (owner, key),
        )
    return {"status": "deleted", "paper_key": key}
