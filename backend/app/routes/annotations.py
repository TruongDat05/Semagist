"""Owner-scoped per-paper annotations and reading-state endpoints."""

from datetime import datetime, timezone
import json
import math
import re
from typing import Literal, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.catalog import ID_PATTERN
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import get_current_user

router = APIRouter(prefix="/annotations", tags=["annotations"])

AnnotationKind = Literal["highlight", "bold", "underline", "note", "area", "ink"]
AnnotationColor = Literal["amber", "moss", "sky", "rose"]

MAX_PAPER_KEY_LEN = 64
MAX_QUOTE_LEN = 2000
MAX_CONTEXT_LEN = 240
MAX_BODY_LEN = 4000
MAX_ANCHOR_LEN = 256
MAX_OFFSET = 5_000_000
MAX_GEOMETRY_LEN = 65536
MAX_ANNOTATIONS_PER_PAPER = 500
MIN_FONT_SIZE = 12
MAX_FONT_SIZE = 28


def _validate_spatial_geometry(kind: str, raw: str) -> str:
    cleaned = (raw or "").strip()
    if kind not in ("area", "ink"):
        if cleaned:
            raise ValueError("Spatial geometry is only supported for area and ink annotations.")
        return ""
    if not cleaned:
        raise ValueError(f"Spatial geometry is required for {kind} annotations.")
    try:
        data = json.loads(cleaned)
    except Exception as exc:
        raise ValueError("Invalid spatial annotation geometry JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError("Spatial annotation geometry must be a JSON object.")
    anchor_id = data.get("anchorId", "")
    anchor_path = data.get("anchorPath", [])
    if not isinstance(anchor_id, str) or len(anchor_id) > MAX_ANCHOR_LEN:
        raise ValueError("Invalid spatial anchorId.")
    if anchor_id and not re.fullmatch(r"[A-Za-z0-9_.:-]+", anchor_id):
        raise ValueError("Invalid spatial anchorId characters.")
    if not isinstance(anchor_path, list) or len(anchor_path) > 32 or not all(
        isinstance(i, int) and not isinstance(i, bool) and 0 <= i < 100_000 for i in anchor_path
    ):
        raise ValueError("Invalid spatial anchorPath.")
    if not anchor_id and not anchor_path:
        raise ValueError("Spatial annotation must include an anchorId or anchorPath.")

    def _num(v: object, lo: float, hi: float) -> float:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not (lo <= float(v) <= hi):
            raise ValueError("Spatial coordinate out of range.")
        return round(float(v), 6)

    normalized: dict[str, object] = {"anchorId": anchor_id, "anchorPath": anchor_path}
    if kind == "area":
        x = _num(data.get("x"), -0.25, 1.25)
        y = _num(data.get("y"), -0.25, 1.25)
        w = _num(data.get("w"), 0.001, 1.5)
        h = _num(data.get("h"), 0.001, 1.5)
        normalized.update({"x": x, "y": y, "w": w, "h": h})
    else:
        strokes = data.get("strokes")
        if not isinstance(strokes, list) or not (1 <= len(strokes) <= 64):
            raise ValueError("Ink annotation requires 1 to 64 strokes.")
        clean_strokes: list[list[list[float]]] = []
        for stroke in strokes:
            if not isinstance(stroke, list) or not (2 <= len(stroke) <= 1024):
                raise ValueError("Each ink stroke must contain 2 to 1024 points.")
            clean_pts: list[list[float]] = []
            for pt in stroke:
                if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                    raise ValueError("Invalid ink stroke point.")
                clean_pts.append([_num(pt[0], -0.25, 1.25), _num(pt[1], -0.25, 1.25)])
            clean_strokes.append(clean_pts)
        stroke_width = _num(data.get("strokeWidth", 2.4), 0.5, 16.0)
        normalized.update({"strokes": clean_strokes, "strokeWidth": stroke_width})
    return json.dumps(normalized, separators=(",", ":"))


def _validate_paper_key(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid arXiv paper identifier.")
    if value != value.strip() or not value or len(value) > MAX_PAPER_KEY_LEN:
        raise ValueError("Invalid arXiv paper identifier.")
    if not re.fullmatch(ID_PATTERN, value):
        raise ValueError("Invalid arXiv paper identifier.")
    return value


def _utf16_len(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


class AnnotationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_key: str = Field(min_length=1, max_length=MAX_PAPER_KEY_LEN)
    kind: AnnotationKind
    quote: str = Field(default="", max_length=MAX_QUOTE_LEN)
    prefix: str = Field(default="", max_length=MAX_CONTEXT_LEN)
    suffix: str = Field(default="", max_length=MAX_CONTEXT_LEN)
    start_offset: Optional[int] = Field(default=None, ge=0, le=MAX_OFFSET)
    end_offset: Optional[int] = Field(default=None, ge=0, le=MAX_OFFSET)
    body: str = Field(default="", max_length=MAX_BODY_LEN)
    color: AnnotationColor = "amber"
    geometry_json: str = Field(default="", max_length=MAX_GEOMETRY_LEN)

    @field_validator("paper_key")
    @classmethod
    def check_paper_key(cls, value: str) -> str:
        return _validate_paper_key(value)

    @field_validator("body")
    @classmethod
    def normalize_body(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_selector_bounds(self) -> "AnnotationCreate":
        has_quote = bool(self.quote.strip())
        has_start = self.start_offset is not None
        has_end = self.end_offset is not None

        if has_start != has_end:
            raise ValueError("Both start_offset and end_offset must be provided together.")

        self.geometry_json = _validate_spatial_geometry(self.kind, self.geometry_json)

        if self.kind in ("highlight", "bold", "underline"):
            if not has_quote:
                raise ValueError("A non-empty quote is required for text formatting annotations.")
        elif self.kind in ("area", "ink"):
            if has_start or has_end or self.prefix or self.suffix:
                raise ValueError("Spatial annotations cannot include text selector offsets.")
        else:
            if not self.body:
                raise ValueError("Note body cannot be empty.")
            if not has_quote and (has_start or self.prefix or self.suffix):
                raise ValueError("Standalone notes cannot include selector offsets or quote context.")

        if has_start and has_end:
            if not has_quote:
                raise ValueError("Offsets require a non-empty quote.")
            assert self.start_offset is not None and self.end_offset is not None
            if self.end_offset <= self.start_offset:
                raise ValueError("end_offset must be greater than start_offset.")
            span = self.end_offset - self.start_offset
            if span > MAX_QUOTE_LEN:
                raise ValueError(f"Annotation span cannot exceed {MAX_QUOTE_LEN} characters.")
            min_len = len(self.quote)
            max_len = max(min_len, _utf16_len(self.quote))
            if span < min_len or span > max_len:
                raise ValueError("Selector offsets do not match quote length.")

        return self


class AnnotationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: Optional[str] = Field(default=None, max_length=MAX_BODY_LEN)
    color: Optional[AnnotationColor] = None

    @field_validator("body")
    @classmethod
    def normalize_body(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return value.strip()

    @model_validator(mode="after")
    def require_change(self) -> "AnnotationUpdate":
        if self.body is None and self.color is None:
            raise ValueError("Provide a note body or color to update.")
        return self


class AnnotationOut(BaseModel):
    annotation_id: str
    paper_key: str
    kind: AnnotationKind
    quote: str
    prefix: str
    suffix: str
    start_offset: Optional[int]
    end_offset: Optional[int]
    body: str
    color: AnnotationColor
    geometry_json: str = ""
    created_at: str
    updated_at: str


class ReadingStateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    paper_key: str = Field(min_length=1, max_length=MAX_PAPER_KEY_LEN)
    anchor: str = Field(default="", max_length=MAX_ANCHOR_LEN)
    scroll_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    font_size: int = Field(default=17, ge=MIN_FONT_SIZE, le=MAX_FONT_SIZE)

    @field_validator("paper_key")
    @classmethod
    def check_paper_key(cls, value: str) -> str:
        return _validate_paper_key(value)

    @field_validator("anchor")
    @classmethod
    def check_anchor(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned and not re.fullmatch(r"[A-Za-z0-9_.:-]+", cleaned):
            raise ValueError("Invalid anchor identifier.")
        return cleaned


class ReadingStateOut(BaseModel):
    paper_key: str
    anchor: str
    scroll_ratio: float
    font_size: int
    updated_at: Optional[str] = None


def _row_to_annotation(row) -> AnnotationOut:
    return AnnotationOut(
        annotation_id=row["annotation_id"],
        paper_key=row["paper_key"],
        kind=row["kind"],
        quote=row["quote"],
        prefix=row["prefix"],
        suffix=row["suffix"],
        start_offset=row["start_offset"],
        end_offset=row["end_offset"],
        body=row["body"],
        color=row["color"],
        geometry_json=row["geometry_json"] if "geometry_json" in row.keys() else "",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _require_query_paper_key(paper_key: str) -> str:
    try:
        return _validate_paper_key(paper_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("", response_model=list[AnnotationOut])
def list_annotations(
    paper_key: str = Query(..., min_length=1, max_length=MAX_PAPER_KEY_LEN),
    owner: str = Depends(get_current_user),
) -> list[AnnotationOut]:
    """List annotations owned by the current user for an exact arXiv paper key."""
    key = _require_query_paper_key(paper_key)
    rows = get_connection().execute(
        """
        SELECT annotation_id, paper_key, kind, quote, prefix, suffix,
               start_offset, end_offset, body, color, geometry_json, created_at, updated_at
        FROM annotations
        WHERE owner_id = ? AND paper_key = ?
        ORDER BY CASE WHEN start_offset IS NULL THEN 1 ELSE 0 END,
                 start_offset ASC,
                 created_at ASC,
                 annotation_id ASC
        """,
        (owner, key),
    ).fetchall()
    return [_row_to_annotation(row) for row in rows]


@router.post("", response_model=AnnotationOut, status_code=status.HTTP_201_CREATED)
def create_annotation(
    payload: AnnotationCreate,
    owner: str = Depends(get_current_user),
) -> AnnotationOut:
    """Create a per-paper highlight, style, inline note, or standalone sticky note."""
    now = datetime.now(timezone.utc).isoformat()
    annotation_id = f"ann_{uuid.uuid4().hex[:20]}"

    with transaction() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM annotations WHERE owner_id = ? AND paper_key = ?",
            (owner, payload.paper_key),
        ).fetchone()[0]
        if count >= MAX_ANNOTATIONS_PER_PAPER:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This paper has reached the annotation limit. Remove an older note first.",
            )
        conn.execute(
            """
            INSERT INTO annotations (
                annotation_id, owner_id, paper_key, kind, quote, prefix, suffix,
                start_offset, end_offset, body, color, geometry_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                annotation_id,
                owner,
                payload.paper_key,
                payload.kind,
                payload.quote,
                payload.prefix,
                payload.suffix,
                payload.start_offset,
                payload.end_offset,
                payload.body,
                payload.color,
                payload.geometry_json,
                now,
                now,
            ),
        )
        row = conn.execute(
            """
            SELECT annotation_id, paper_key, kind, quote, prefix, suffix,
                   start_offset, end_offset, body, color, geometry_json, created_at, updated_at
            FROM annotations
            WHERE annotation_id = ? AND owner_id = ?
            """,
            (annotation_id, owner),
        ).fetchone()
    return _row_to_annotation(row)


# Registered before /{annotation_id} so static /reading-state path is never shadowed.
@router.get("/reading-state", response_model=ReadingStateOut)
def get_reading_state(
    paper_key: str = Query(..., min_length=1, max_length=MAX_PAPER_KEY_LEN),
    owner: str = Depends(get_current_user),
) -> ReadingStateOut:
    """Return the saved reading position and typography state for this owner and paper."""
    key = _require_query_paper_key(paper_key)
    row = get_connection().execute(
        """
        SELECT paper_key, anchor, scroll_ratio, font_size, updated_at
        FROM reading_states
        WHERE owner_id = ? AND paper_key = ?
        """,
        (owner, key),
    ).fetchone()
    if not row:
        return ReadingStateOut(
            paper_key=key,
            anchor="",
            scroll_ratio=0.0,
            font_size=17,
            updated_at=None,
        )
    return ReadingStateOut(
        paper_key=row["paper_key"],
        anchor=row["anchor"],
        scroll_ratio=float(row["scroll_ratio"]),
        font_size=int(row["font_size"]),
        updated_at=row["updated_at"],
    )


@router.put("/reading-state", response_model=ReadingStateOut)
def upsert_reading_state(
    payload: ReadingStateUpdate,
    owner: str = Depends(get_current_user),
) -> ReadingStateOut:
    """Persist the owner's reading anchor, scroll ratio, and font size for a paper."""
    now = datetime.now(timezone.utc).isoformat()
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO reading_states (owner_id, paper_key, anchor, scroll_ratio, font_size, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_id, paper_key) DO UPDATE SET
                anchor = excluded.anchor,
                scroll_ratio = excluded.scroll_ratio,
                font_size = excluded.font_size,
                updated_at = excluded.updated_at
            """,
            (owner, payload.paper_key, payload.anchor, payload.scroll_ratio, payload.font_size, now),
        )
    return ReadingStateOut(
        paper_key=payload.paper_key,
        anchor=payload.anchor,
        scroll_ratio=payload.scroll_ratio,
        font_size=payload.font_size,
        updated_at=now,
    )


@router.patch("/{annotation_id}", response_model=AnnotationOut)
def update_annotation(
    annotation_id: str,
    payload: AnnotationUpdate,
    owner: str = Depends(get_current_user),
) -> AnnotationOut:
    """Update the body or color of an annotation owned by the caller."""
    now = datetime.now(timezone.utc).isoformat()
    with transaction() as conn:
        existing = conn.execute(
            """
            SELECT annotation_id, paper_key, kind, quote, prefix, suffix,
                   start_offset, end_offset, body, color, geometry_json, created_at, updated_at
            FROM annotations
            WHERE annotation_id = ? AND owner_id = ?
            """,
            (annotation_id, owner),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Annotation not found")

        next_body = existing["body"] if payload.body is None else payload.body
        next_color = existing["color"] if payload.color is None else payload.color
        if existing["kind"] == "note" and not next_body.strip():
            raise HTTPException(
                status_code=422,
                detail="Note body cannot be empty.",
            )

        conn.execute(
            """
            UPDATE annotations
            SET body = ?, color = ?, updated_at = ?
            WHERE annotation_id = ? AND owner_id = ?
            """,
            (next_body, next_color, now, annotation_id, owner),
        )
        updated = conn.execute(
            """
            SELECT annotation_id, paper_key, kind, quote, prefix, suffix,
                   start_offset, end_offset, body, color, geometry_json, created_at, updated_at
            FROM annotations
            WHERE annotation_id = ? AND owner_id = ?
            """,
            (annotation_id, owner),
        ).fetchone()
    return _row_to_annotation(updated)


@router.delete("/{annotation_id}")
def delete_annotation(
    annotation_id: str,
    owner: str = Depends(get_current_user),
) -> dict[str, str]:
    """Delete an annotation owned by the caller."""
    with transaction() as conn:
        deleted = conn.execute(
            "DELETE FROM annotations WHERE annotation_id = ? AND owner_id = ?",
            (annotation_id, owner),
        ).rowcount
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Annotation not found")
    return {"status": "deleted", "annotation_id": annotation_id}
