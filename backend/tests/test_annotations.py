"""Tests for per-paper annotations and reading-state APIs."""

import hashlib
import uuid

import httpx
import pytest

from backend.app.core.db import get_connection, transaction
from backend.app.main import app as main_app


@pytest.fixture
def annotations_app():
    return main_app


def _register_session(owner_id: str, token: str) -> dict[str, str]:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sessions (token_hash, owner_id) VALUES (?, ?)",
            (token_hash, owner_id),
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_annotations_crud_persistence_and_version_scoping(annotations_app):
    owner_headers = _register_session("user-alice", "tok-alice-secret")
    paper_v7 = "1706.03762v7"
    paper_v6 = "1706.03762v6"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=annotations_app), base_url="http://test"
    ) as client:
        # Highlight
        r_hl = await client.post(
            "/api/v1/annotations",
            headers=owner_headers,
            json={
                "paper_key": paper_v7,
                "kind": "highlight",
                "quote": "Attention Is All You Need",
                "prefix": "Title: ",
                "suffix": " authors",
                "start_offset": 7,
                "end_offset": 32,
                "body": "",
                "color": "amber",
            },
        )
        assert r_hl.status_code == 201, r_hl.text
        hl = r_hl.json()
        assert hl["kind"] == "highlight"
        assert hl["paper_key"] == paper_v7
        assert hl["start_offset"] == 7
        assert hl["end_offset"] == 32

        # Bold, underline, inline note, standalone sticky note
        r_bold = await client.post(
            "/api/v1/annotations",
            headers=owner_headers,
            json={
                "paper_key": paper_v7,
                "kind": "bold",
                "quote": "scaled dot-product attention",
                "prefix": "We call our particular attention ",
                "suffix": ".",
                "start_offset": 120,
                "end_offset": 148,
                "color": "moss",
            },
        )
        assert r_bold.status_code == 201

        r_ul = await client.post(
            "/api/v1/annotations",
            headers=owner_headers,
            json={
                "paper_key": paper_v7,
                "kind": "underline",
                "quote": "multi-head attention",
                "start_offset": 200,
                "end_offset": 220,
                "color": "sky",
            },
        )
        assert r_ul.status_code == 201

        r_inline_note = await client.post(
            "/api/v1/annotations",
            headers=owner_headers,
            json={
                "paper_key": paper_v7,
                "kind": "note",
                "quote": "positional encodings",
                "prefix": "add ",
                "suffix": " to the input embeddings",
                "start_offset": 310,
                "end_offset": 330,
                "body": "Compare with RoPE in later transformers.",
                "color": "rose",
            },
        )
        assert r_inline_note.status_code == 201
        inline_note = r_inline_note.json()

        r_sticky = await client.post(
            "/api/v1/annotations",
            headers=owner_headers,
            json={
                "paper_key": paper_v7,
                "kind": "note",
                "quote": "",
                "body": "Overall takeaway: recurrence removed completely.",
                "color": "amber",
            },
        )
        assert r_sticky.status_code == 201
        sticky = r_sticky.json()
        assert sticky["start_offset"] is None
        assert sticky["end_offset"] is None

        # Persistence in SQLite & listing ordered by offset then standalone
        listed = await client.get(
            "/api/v1/annotations",
            headers=owner_headers,
            params={"paper_key": paper_v7},
        )
        assert listed.status_code == 200
        items = listed.json()
        assert len(items) == 5
        assert [item["kind"] for item in items] == ["highlight", "bold", "underline", "note", "note"]
        assert items[-1]["annotation_id"] == sticky["annotation_id"]

        # Exact version separation: v6 does not inherit v7 annotations
        listed_v6 = await client.get(
            "/api/v1/annotations",
            headers=owner_headers,
            params={"paper_key": paper_v6},
        )
        assert listed_v6.status_code == 200
        assert listed_v6.json() == []

        # Edit note body and color
        patched = await client.patch(
            f"/api/v1/annotations/{inline_note['annotation_id']}",
            headers=owner_headers,
            json={"body": "Updated note: sinusoidal vs RoPE.", "color": "moss"},
        )
        assert patched.status_code == 200
        assert patched.json()["body"] == "Updated note: sinusoidal vs RoPE."
        assert patched.json()["color"] == "moss"

        # Empty body on note update rejected
        bad_patch = await client.patch(
            f"/api/v1/annotations/{inline_note['annotation_id']}",
            headers=owner_headers,
            json={"body": "   "},
        )
        assert bad_patch.status_code == 422

        # Delete annotation
        deleted = await client.delete(
            f"/api/v1/annotations/{hl['annotation_id']}",
            headers=owner_headers,
        )
        assert deleted.status_code == 200
        assert deleted.json()["status"] == "deleted"

        # Verify deletion persisted in DB
        row = get_connection().execute(
            "SELECT * FROM annotations WHERE annotation_id = ?",
            (hl["annotation_id"],),
        ).fetchone()
        assert row is None

        # Deleting again returns 404
        deleted_again = await client.delete(
            f"/api/v1/annotations/{hl['annotation_id']}",
            headers=owner_headers,
        )
        assert deleted_again.status_code == 404


@pytest.mark.asyncio
async def test_annotations_and_reading_state_owner_isolation(annotations_app):
    alice = _register_session("owner-alice", "token-alice")
    bob = _register_session("owner-bob", "token-bob")
    paper_key = "2410.12345v1"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=annotations_app), base_url="http://test"
    ) as client:
        # Unauthenticated requests fail cleanly
        assert (await client.get("/api/v1/annotations", params={"paper_key": paper_key})).status_code == 401
        assert (
            await client.post(
                "/api/v1/annotations",
                json={"paper_key": paper_key, "kind": "note", "body": "No auth"},
            )
        ).status_code == 401
        assert (
            await client.get("/api/v1/annotations/reading-state", params={"paper_key": paper_key})
        ).status_code == 401

        created = await client.post(
            "/api/v1/annotations",
            headers=alice,
            json={
                "paper_key": paper_key,
                "kind": "note",
                "quote": "sparse routing",
                "start_offset": 10,
                "end_offset": 24,
                "body": "Alice private note",
                "color": "amber",
            },
        )
        assert created.status_code == 201
        ann_id = created.json()["annotation_id"]

        # Bob cannot list, modify, or delete Alice's annotation
        assert (
            await client.get("/api/v1/annotations", headers=bob, params={"paper_key": paper_key})
        ).json() == []
        assert (
            await client.patch(
                f"/api/v1/annotations/{ann_id}",
                headers=bob,
                json={"body": "Hijacked"},
            )
        ).status_code == 404
        assert (await client.delete(f"/api/v1/annotations/{ann_id}", headers=bob)).status_code == 404

        # Alice's annotation remains untouched
        alice_items = (
            await client.get("/api/v1/annotations", headers=alice, params={"paper_key": paper_key})
        ).json()
        assert len(alice_items) == 1
        assert alice_items[0]["body"] == "Alice private note"

        # Reading state is isolated per owner
        put_alice = await client.put(
            "/api/v1/annotations/reading-state",
            headers=alice,
            json={"paper_key": paper_key, "anchor": "pl-S3.p2", "scroll_ratio": 0.42, "font_size": 19},
        )
        assert put_alice.status_code == 200

        bob_state = (
            await client.get("/api/v1/annotations/reading-state", headers=bob, params={"paper_key": paper_key})
        ).json()
        assert bob_state["anchor"] == ""
        assert bob_state["scroll_ratio"] == 0.0
        assert bob_state["font_size"] == 17


@pytest.mark.asyncio
async def test_wrong_selector_bounds_and_invalid_paper_keys_rejected(annotations_app):
    owner = _register_session("owner-bounds", "token-bounds")
    valid_paper = "1706.03762v7"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=annotations_app), base_url="http://test"
    ) as client:
        invalid_payloads = [
            # UUID instead of arXiv ID
            {"paper_key": str(uuid.uuid4()), "kind": "note", "body": "Valid body"},
            # Arbitrary string paper_key
            {"paper_key": "not-an-arxiv-id", "kind": "note", "body": "Valid body"},
            # Empty quote for highlight
            {"paper_key": valid_paper, "kind": "highlight", "quote": "   ", "start_offset": 0, "end_offset": 3},
            # Empty body for note
            {"paper_key": valid_paper, "kind": "note", "quote": "", "body": "   "},
            # Standalone note with offsets or context
            {"paper_key": valid_paper, "kind": "note", "quote": "", "start_offset": 0, "end_offset": 5, "body": "Note"},
            {"paper_key": valid_paper, "kind": "note", "quote": "", "prefix": "abc", "body": "Note"},
            # Single offset without the other
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "start_offset": 0},
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "end_offset": 5},
            # Negative or inverted or zero-length offsets
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "start_offset": -1, "end_offset": 4},
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "start_offset": 10, "end_offset": 5},
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "start_offset": 10, "end_offset": 10},
            # Offset span mismatched with quote length
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "start_offset": 0, "end_offset": 50},
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello world", "start_offset": 0, "end_offset": 3},
            # Quote exceeds max length (2000)
            {"paper_key": valid_paper, "kind": "highlight", "quote": "a" * 2001},
            # Invalid color
            {"paper_key": valid_paper, "kind": "highlight", "quote": "hello", "color": "neon"},
            # Invalid kind
            {"paper_key": valid_paper, "kind": "strike", "quote": "hello"},
        ]

        for payload in invalid_payloads:
            resp = await client.post("/api/v1/annotations", headers=owner, json=payload)
            assert resp.status_code == 422, f"Expected 422 for {payload}, got {resp.status_code}: {resp.text}"

        # Valid non-BMP math symbol quote (UTF-16 length 7 vs Python len 5) is accepted
        math_quote = "𝑥 + 𝑦"
        utf16_len = len(math_quote.encode("utf-16-le")) // 2
        assert utf16_len == 7
        ok_math = await client.post(
            "/api/v1/annotations",
            headers=owner,
            json={
                "paper_key": valid_paper,
                "kind": "highlight",
                "quote": math_quote,
                "start_offset": 100,
                "end_offset": 100 + utf16_len,
                "color": "sky",
            },
        )
        assert ok_math.status_code == 201, ok_math.text

        # Invalid paper_key on GET annotations and reading-state
        assert (
            await client.get("/api/v1/annotations", headers=owner, params={"paper_key": str(uuid.uuid4())})
        ).status_code == 422
        assert (
            await client.get(
                "/api/v1/annotations/reading-state",
                headers=owner,
                params={"paper_key": "bad/key"},
            )
        ).status_code == 422


@pytest.mark.asyncio
async def test_reading_state_roundtrip_and_bounds(annotations_app):
    owner = _register_session("owner-reader", "token-reader")
    paper_key = "1706.03762v7"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=annotations_app), base_url="http://test"
    ) as client:
        # Initial default
        initial = await client.get(
            "/api/v1/annotations/reading-state",
            headers=owner,
            params={"paper_key": paper_key},
        )
        assert initial.status_code == 200
        assert initial.json() == {
            "paper_key": paper_key,
            "anchor": "",
            "scroll_ratio": 0.0,
            "font_size": 17,
            "updated_at": None,
        }

        # Upsert & update
        saved1 = await client.put(
            "/api/v1/annotations/reading-state",
            headers=owner,
            json={"paper_key": paper_key, "anchor": "pl-S2.SS1", "scroll_ratio": 0.25, "font_size": 19},
        )
        assert saved1.status_code == 200
        assert saved1.json()["updated_at"] is not None

        saved2 = await client.put(
            "/api/v1/annotations/reading-state",
            headers=owner,
            json={"paper_key": paper_key, "anchor": "pl-S4.p3", "scroll_ratio": 0.78, "font_size": 21},
        )
        assert saved2.status_code == 200

        fetched = await client.get(
            "/api/v1/annotations/reading-state",
            headers=owner,
            params={"paper_key": paper_key},
        )
        assert fetched.status_code == 200
        data = fetched.json()
        assert data["anchor"] == "pl-S4.p3"
        assert data["scroll_ratio"] == pytest.approx(0.78)
        assert data["font_size"] == 21

        # Validation bounds
        for bad in [
            {"paper_key": paper_key, "scroll_ratio": -0.1, "font_size": 17},
            {"paper_key": paper_key, "scroll_ratio": 1.2, "font_size": 17},
            {"paper_key": paper_key, "scroll_ratio": 0.5, "font_size": 8},
            {"paper_key": paper_key, "scroll_ratio": 0.5, "font_size": 40},
            {"paper_key": paper_key, "anchor": "<script>alert(1)</script>", "scroll_ratio": 0.5, "font_size": 17},
            {"paper_key": "invalid-id", "anchor": "pl-S1", "scroll_ratio": 0.5, "font_size": 17},
        ]:
            resp = await client.put("/api/v1/annotations/reading-state", headers=owner, json=bad)
            assert resp.status_code == 422, f"Expected 422 for {bad}, got {resp.status_code}"


@pytest.mark.asyncio
async def test_spatial_area_and_ink_annotations_persist_and_validate(annotations_app):
    import json

    owner = _register_session("user-zotero", "tok-zotero-secret")
    paper_key = "2504.01346v1"
    area_geom = json.dumps({
        "anchorId": "pl-fig1",
        "anchorPath": [0, 2, 1],
        "x": 0.1,
        "y": 0.2,
        "w": 0.45,
        "h": 0.35,
    })
    ink_geom = json.dumps({
        "anchorId": "pl-S2.p1",
        "anchorPath": [1, 0],
        "strokeWidth": 2.4,
        "strokes": [[[0.15, 0.25], [0.25, 0.3], [0.4, 0.35]]],
    })

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=annotations_app), base_url="http://test"
    ) as client:
        r_area = await client.post(
            "/api/v1/annotations",
            headers=owner,
            json={
                "paper_key": paper_key,
                "kind": "area",
                "body": "Important ablation region",
                "color": "moss",
                "geometry_json": area_geom,
            },
        )
        assert r_area.status_code == 201, r_area.text
        created_area = r_area.json()
        assert created_area["kind"] == "area"
        assert json.loads(created_area["geometry_json"])["w"] == pytest.approx(0.45)

        r_ink = await client.post(
            "/api/v1/annotations",
            headers=owner,
            json={
                "paper_key": paper_key,
                "kind": "ink",
                "body": "",
                "color": "sky",
                "geometry_json": ink_geom,
            },
        )
        assert r_ink.status_code == 201, r_ink.text

        listed = await client.get(
            "/api/v1/annotations",
            headers=owner,
            params={"paper_key": paper_key},
        )
        assert listed.status_code == 200
        kinds = {item["kind"]: item for item in listed.json()}
        assert "area" in kinds and "ink" in kinds
        assert json.loads(kinds["area"]["geometry_json"])["w"] == pytest.approx(0.45)

        # Invalid out-of-range coordinates or mixed selector offsets fail closed with 422
        bad_area = await client.post(
            "/api/v1/annotations",
            headers=owner,
            json={
                "paper_key": paper_key,
                "kind": "area",
                "geometry_json": json.dumps({
                    "anchorId": "pl-fig1",
                    "anchorPath": [0],
                    "x": -0.5,
                    "y": 0.1,
                    "w": 0.3,
                    "h": 0.3,
                }),
            },
        )
        assert bad_area.status_code == 422

        bad_mixed = await client.post(
            "/api/v1/annotations",
            headers=owner,
            json={
                "paper_key": paper_key,
                "kind": "ink",
                "quote": "abc",
                "start_offset": 0,
                "end_offset": 3,
                "geometry_json": ink_geom,
            },
        )
        assert bad_mixed.status_code == 422
