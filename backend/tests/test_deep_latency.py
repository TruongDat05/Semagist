"""Deep Research must retain source audits within its interactive time budget."""
import time

import httpx
import pytest

from backend.app.agent.model_router import ModelRouter, generate_bounded
from backend.app.agent.research import research_settings
from backend.app.core.config import get_settings, settings_context
from backend.app.providers.client import LLMClient


@pytest.mark.parametrize('depth', ['concise', 'standard', 'deep'])
def test_deep_deadline_cannot_be_extended_by_a_slower_base_profile(depth):
    base = get_settings().model_copy(deep=True)
    base.limits.turn_timeout_seconds = 1800
    resolved = research_settings(base, depth, deep_research=True)
    assert resolved.limits.turn_timeout_seconds <= 195
    assert resolved.limits.model_timeout_seconds <= 130
    assert resolved.answering.minimum_correction_seconds + resolved.answering.final_audit_reserve_seconds < 100
    assert base.limits.turn_timeout_seconds == 1800
    assert resolved.answering.enable_reasoning
    # Keep the source context and complete claim audit available.
    assert resolved.answering.max_context_bytes >= 350000
    assert resolved.limits.model_context_tokens >= 131072


@pytest.mark.asyncio
async def test_deep_wire_request_bounds_thinking_without_cutting_the_answer(monkeypatch):
    settings = research_settings(get_settings(), 'deep', deep_research=True)
    settings.mock_providers = False
    sent = []
    real_client = httpx.AsyncClient

    def handler(request):
        import json
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={
            'choices': [{'message': {'content': '{"answer_draft":{"claims":[],"disposition":"abstained"}}'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 20},
        })

    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with settings_context(settings):
        await generate_bounded(ModelRouter(settings=settings), LLMClient(),
            [{'role': 'user', 'content': 'Read the supplied sources.'}], None,
            time.monotonic() + 195, output_token_cap=6000, stage='draft0')
    body = sent[0]
    assert body['thinking']['type'] == 'enabled'
    assert body['reasoning_effort'] == 'low'
    assert 0 < body['thinking']['budget_tokens'] <= 4096
    assert 6000 < body['max_tokens'] <= 6000 + 4096
    assert body['response_format']['json_schema']['schema']['properties'].keys() == {'answer_draft'}


@pytest.mark.asyncio
async def test_deep_repair_keeps_answer_space_and_reserves_a_bounded_final_audit():
    from backend.app.agent.self_healing import run_answering
    from backend.app.providers.client import mock_answering_stage
    from backend.app.core.schemas import ParagraphInput, EvidenceResult
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.retrieval.hybrid import group_chunks_by_parent

    chunks = chunk_paper([ParagraphInput(id='p', section_id='s', section_path='Method', order=0,
        text='The method uses bounded neighbor sampling to reduce graph memory.')], paper_id='paper')
    calls = {}

    class Gateway:
        async def generate_step(self, **kwargs):
            calls[self.expected_stage] = kwargs
            result = mock_answering_stage(self.expected_stage, self.stage_payload)
            if self.expected_stage == 'audit0':
                report = result['verification_report']
                report.claims[0].verdict = 'contradicted'
                report.aspects[0].answer_coverage = 'partial'
            return {**result, 'usage': {'input_tokens': 100, 'output_tokens': 100}}

    async def retrieve(**kwargs):
        return EvidenceResult(request_id='r', paper_id='paper', status='ok', retrieval_mode='B4',
            evidence=group_chunks_by_parent([(chunks[0], 1)]))

    settings = get_settings().model_copy(deep=True)
    result = await run_answering('r', 'paper', 'owner', 'Explain the memory mechanism.', settings=settings,
        gateway=Gateway(), chunks=chunks, source_version='v1', retrieve=retrieve,
        deep_research=True, response_depth='deep')
    assert result.status.value == 'completed'
    assert result.answering_metadata.correction_count == 1
    assert calls['draft0']['reasoning_budget_tokens'] == 4096
    assert calls['correction1']['reasoning_budget_tokens'] == 2048
    assert calls['correction1']['max_tokens'] == 6000 + 2048
    assert calls['audit1']['reasoning_budget_tokens'] == 2048
    assert calls['audit1']['max_tokens'] == 8192 + 2048
