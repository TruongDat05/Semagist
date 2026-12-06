"""Tests for per-paper Notion/GoodNotes notebook endpoints."""

import hashlib

import httpx
import pytest

from backend.app.core.db import transaction
from backend.app.main import app as main_app


@pytest.mark.asyncio
async def test_public_plan_notebook_allowances_match_enforcement():
    from backend.app.core.notebook_limits import NOTEBOOK_LIMITS

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/credits/plans")
    assert response.status_code == 200
    plans = response.json()['plans']
    assert {plan['id']: plan['notebook_limit'] for plan in plans} == {
        key: NOTEBOOK_LIMITS[key] for key in ('free', 'pro', 'max')
    }


def _register_session(owner_id: str, token: str) -> dict[str, str]:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sessions (token_hash, owner_id) VALUES (?, ?)",
            (token_hash, owner_id),
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_notebook_crud_isolation_and_annotation_listing():
    alice = _register_session("nb-alice", "tok-nb-alice")
    bob = _register_session("nb-bob", "tok-nb-bob")
    paper_a = "2504.01346v1"
    paper_b = "1706.03762v7"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_app), base_url="http://test"
    ) as client:
        # Initially empty
        r0 = await client.get("/api/v1/notebooks", headers=alice)
        assert r0.status_code == 200
        assert r0.json() == []

        # Alice creates a Notion + GoodNotes notebook for paper_a
        put_payload = {
            "paper_title": "Reasoning in LLMs",
            "canonical_url": f"https://arxiv.org/html/{paper_a}",
            "blocks": [
                {"id": "b1", "type": "heading1", "text": "Key Method"},
                {"id": "b2", "type": "bullet", "text": "Chain-of-thought verification", "indent": 0},
                {
                    "id": "b3",
                    "type": "image",
                    "text": "",
                    "imageUrl": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
                    "caption": "Figure 1",
                },
                {
                    "id": "b4",
                    "type": "sketch",
                    "text": "",
                    "sketchBg": "dots",
                    "strokes": [{"color": "currentColor", "width": 2.4, "points": [[0.1, 0.2], [0.5, 0.6]]}],
                },
            ],
        }
        r_put = await client.put(f"/api/v1/notebooks/{paper_a}", headers=alice, json=put_payload)
        assert r_put.status_code == 200, r_put.text
        saved = r_put.json()
        assert saved["paper_key"] == paper_a
        assert len(saved["blocks"]) == 4

        # Bob adds only a highlight annotation to paper_b
        r_ann = await client.post(
            "/api/v1/annotations",
            headers=bob,
            json={
                "paper_key": paper_b,
                "kind": "note",
                "quote": "",
                "body": "Important attention baseline",
                "color": "amber",
            },
        )
        assert r_ann.status_code == 201

        # Alice sees only paper_a; Bob sees only paper_b
        alice_list = (await client.get("/api/v1/notebooks", headers=alice)).json()
        assert len(alice_list) == 1
        assert alice_list[0]["paper_key"] == paper_a
        assert alice_list[0]["has_images"] is True
        assert alice_list[0]["has_sketches"] is True
        assert alice_list[0]["block_count"] == 4

        bob_list = (await client.get("/api/v1/notebooks", headers=bob)).json()
        assert len(bob_list) == 1
        assert bob_list[0]["paper_key"] == paper_b
        assert bob_list[0]["annotation_count"] == 1

        # Saving empty blocks removes the notebook from the list cleanly
        r_clear = await client.put(
            f"/api/v1/notebooks/{paper_a}",
            headers=alice,
            json={"paper_title": "Reasoning in LLMs", "blocks": [{"id": "b0", "type": "paragraph", "text": "   "}]},
        )
        assert r_clear.status_code == 200
        assert (await client.get("/api/v1/notebooks", headers=alice)).json() == []

        # Supports callout/code block types and Notion text/highlight colors
        r_styled = await client.put(
            f"/api/v1/notebooks/{paper_a}",
            headers=alice,
            json={
                "paper_title": "Reasoning in LLMs",
                "blocks": [
                    {
                        "id": "s1",
                        "type": "callout",
                        "text": "Key ablation gain",
                        "textColor": "blue",
                        "bgColor": "yellow",
                    },
                    {
                        "id": "s2",
                        "type": "code",
                        "text": "loss = kl(p, q)",
                        "textColor": "invalid-ignored",
                        "bgColor": "gray",
                    },
                ],
            },
        )
        assert r_styled.status_code == 200, r_styled.text
        styled_blocks = r_styled.json()["blocks"]
        assert styled_blocks[0]["type"] == "callout"
        assert styled_blocks[0]["textColor"] == "blue"
        assert styled_blocks[0]["bgColor"] == "yellow"
        assert styled_blocks[1]["type"] == "code"
        assert styled_blocks[1]["textColor"] == "default"
        assert styled_blocks[1]["bgColor"] == "gray"

        # Adding an annotation alongside notebook blocks: DELETE removes BOTH cleanly
        await client.post(
            "/api/v1/annotations",
            headers=alice,
            json={"paper_key": paper_a, "kind": "note", "quote": "Self-attention", "body": "Important margin note", "color": "amber"},
        )
        assert len((await client.get("/api/v1/notebooks", headers=alice)).json()) == 1
        r_del = await client.delete(f"/api/v1/notebooks/{paper_a}", headers=alice)
        assert r_del.status_code == 200
        assert r_del.json()["status"] == "deleted"
        assert (await client.get("/api/v1/notebooks", headers=alice)).json() == []
        assert (await client.get(f"/api/v1/annotations?paper_key={paper_a}", headers=alice)).json() == []

        # Verified HTTPS arXiv figure URLs are accepted in image blocks; arbitrary HTTP URLs are rejected
        r_arxiv_img = await client.put(
            f"/api/v1/notebooks/{paper_a}",
            headers=alice,
            json={
                "paper_title": "Reasoning in LLMs",
                "blocks": [
                    {
                        "id": "fig1",
                        "type": "image",
                        "text": "",
                        "imageUrl": "https://arxiv.org/html/2504.01346v1/extracted/fig1.png",
                        "caption": "Figure 1",
                    }
                ],
            },
        )
        assert r_arxiv_img.status_code == 200, r_arxiv_img.text
        r_bad_img = await client.put(
            f"/api/v1/notebooks/{paper_a}",
            headers=alice,
            json={
                "paper_title": "Reasoning in LLMs",
                "blocks": [
                    {
                        "id": "fig_bad",
                        "type": "image",
                        "text": "",
                        "imageUrl": "http://evil.example/img.png",
                        "caption": "Bad",
                    }
                ],
            },
        )
        assert r_bad_img.status_code == 422
