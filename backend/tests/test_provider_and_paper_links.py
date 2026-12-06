"""Tests for configured chat model routing and exact paper link attachments."""

import pytest
import json
import httpx
from backend.tests.test_confirmed_regressions import paper
from backend.app.agent.schemas import AgentRunRequest
from backend.app.agent.model_router import ModelRouter
from backend.app.providers.client import LLMClient
from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
from backend.app.retrieval.hybrid import is_research_extension_query


def test_high_level_routes_to_configured_model():
    """Verify that ModelRouter selects the configured model."""
    router = ModelRouter()
    assert router.get_active_model() == "chat-model"


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['unconfigured-model-a', 'prefix/chat-model'])
async def test_unconfigured_models_cannot_be_called(model):
    with pytest.raises(ValueError, match='only supports'):
        await LLMClient(api_key='test').generate_step(model, [], mock=False)


def test_is_research_extension_recognizes_other_paper_queries():
    """Verify that asking about other papers or links triggers literature scope."""
    assert is_research_extension_query("Tìm bài báo khác về Sparse Attention")
    assert is_research_extension_query("Có paper nào khác so sánh với Transformer không?")
    assert is_research_extension_query("Cho tôi link tới paper Reformer")
    assert is_research_extension_query("Compare with other papers on arXiv")


@pytest.mark.asyncio
@pytest.mark.parametrize("base", ["https://provider.test", "https://provider.test/v1"])
async def test_chat_uses_direct_credentials_and_endpoint(monkeypatch, base):
    """Use API_URL and API_KEY from environment configuration."""
    monkeypatch.setenv("API_URL", base)
    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    monkeypatch.setenv("API_KEY", "test-api-key")
    captured = {}
    actual_client = httpx.AsyncClient

    def respond(request):
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps({
                                "answer_blocks": [
                                    {
                                        "text": "FlashAttention improves IO efficiency [ext_arxiv_2205_14135].",
                                        "evidence_ids": ["ext_arxiv_2205_14135"],
                                    }
                                ]
                            }),
                            "role": "assistant",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 30},
            },
        )

    monkeypatch.setattr(
        "backend.app.providers.client.httpx.AsyncClient",
        lambda **kw: actual_client(transport=httpx.MockTransport(respond), **kw),
    )

    gateway = LLMClient()
    res = await gateway.generate_step(
        model="chat-model",
        messages=[{"role": "user", "content": "Explain FlashAttention"}],
        mock=False,
    )

    assert captured["url"] == "https://provider.test/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer test-api-key"
    assert captured["body"]["model"] == "chat-model"
    assert captured["body"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert len(res["answer_blocks"]) == 1
    assert res["answer_blocks"][0].evidence_ids == ["ext_arxiv_2205_14135"]


@pytest.mark.asyncio
async def test_agent_attaches_exact_paper_links_when_asking_about_another_paper(paper, monkeypatch):
    """Verify that when a user asks about another paper, the exact link is attached."""
    req = AgentRunRequest(
        request_id="req-paper-link-1",
        paper_id=paper,
        question="Có bài báo nào khác giải quyết vấn đề quadratic memory không? Cho tôi link tới paper đó.",
        level="high",
    )

    res, _, _ = await create_or_get_run(req, "owner")
    await _active_run_tasks[("owner", res.run_id)]
    final_run = get_run(res.run_id, "owner")

    assert final_run.status.value in {'completed','partial'}
    assert final_run.answering_metadata.verification_state == 'verified'
    external = [e for e in final_run.evidence if e.source_type == 'external']
    assert external and all(e.source_url and e.source_url.startswith('https://arxiv.org/abs/') for e in external)
    assert any(e.source_url in e.text for e in external)
    assert any(e.passage_id in block.evidence_ids for e in external for block in final_run.answer_blocks)
