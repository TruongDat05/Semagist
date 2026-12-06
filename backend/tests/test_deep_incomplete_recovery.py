"""Deep answers survive a provider that spends the output budget on thinking."""
import time

import httpx
import pytest

from backend.app.agent.model_router import ModelRouter, generate_reliably
from backend.app.agent.research import research_settings
from backend.app.core.config import get_settings
from backend.app.providers.client import StagePayloadError, mock_answering_stage


@pytest.mark.asyncio
@pytest.mark.parametrize('failed_stage', ['draft0', 'audit0', 'correction1', 'audit1'])
@pytest.mark.parametrize('failure', ['length', 'timeout'])
async def test_deep_incomplete_stage_recovers_without_releasing_unchecked_claims(failed_stage, failure):
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import ParagraphInput, EvidenceResult
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.retrieval.hybrid import group_chunks_by_parent

    chunks = chunk_paper([ParagraphInput(id='p', section_id='s', section_path='Method', order=0,
        text='The method uses bounded neighbor sampling to reduce graph memory.')], paper_id='paper')
    calls, events = [], []

    class Gateway:
        async def generate_step(self, **kwargs):
            stage = self.expected_stage
            calls.append((stage, kwargs))
            if stage == failed_stage and sum(s == stage for s, _ in calls) == 1:
                if failure == 'timeout':
                    raise httpx.ReadTimeout('Provider stalled while reasoning')
                # Production audit consumed 5130 thinking tokens out of 6144,
                # ignoring the requested 2048-token thinking budget.
                raise StagePayloadError('Truncated provider output',
                    {'input_tokens': 100, 'output_tokens': 6144, 'reasoning_tokens': 5130},
                    'length', reasoning_enabled=True, reasoning_content_present=True)
            result = mock_answering_stage(stage, self.stage_payload)
            if stage == 'audit0' and failed_stage in {'correction1', 'audit1'}:
                result['verification_report'].claims[0].verdict = 'contradicted'
                result['verification_report'].aspects[0].answer_coverage = 'partial'
            return {**result, 'usage': {'input_tokens': 100, 'output_tokens': 100}}

    async def retrieve(**kwargs):
        return EvidenceResult(request_id='r', paper_id='paper', status='ok', retrieval_mode='B4',
            evidence=group_chunks_by_parent([(chunks[0], 1)]))

    settings = get_settings().model_copy(deep=True)
    settings.mock_providers = False
    result = await run_answering('r', 'paper', 'owner', 'Explain the memory mechanism.', settings=settings,
        gateway=Gateway(), chunks=chunks, source_version='v1', retrieve=retrieve,
        deep_research=True, response_depth='deep', on_event=events.append)
    assert result.status.value == 'completed', result.error_message
    assert result.error_message is None
    assert result.answer_blocks and result.answering_metadata.verification_state == 'verified'
    retried = [kwargs for stage, kwargs in calls if stage == failed_stage]
    assert len(retried) == 2
    assert retried[0]['enable_reasoning'] is True
    assert not retried[1].get('enable_reasoning')
    if failed_stage.startswith('audit'):
        assert retried[0]['max_tokens'] >= 8192 + 2048
        assert retried[1]['max_tokens'] >= 8192
    attempts = [a for a in result.verification_trace.attempts if a['stage'] == failed_stage]
    assert len(attempts) == 2 and not attempts[0]['success'] and attempts[1]['success']
    assert all(e.get('verified') is True for e in events if e['type'] == 'answer_block')


@pytest.mark.asyncio
async def test_recovery_is_bounded_and_preserves_the_shared_deadline():
    calls = []
    settings = research_settings(get_settings(), 'deep', deep_research=True)
    router = ModelRouter(settings=settings)
    deadline = time.monotonic() + 80

    class Gateway:
        async def generate_step(self, **kwargs):
            calls.append(kwargs)
            raise StagePayloadError('Truncated provider output', {'input_tokens': 10, 'output_tokens': 10}, 'length')

    with pytest.raises(StagePayloadError):
        await generate_reliably(router, Gateway(), [{'role': 'user', 'content': 'audit'}], None,
            deadline, stage='audit0', output_token_cap=8192, recover_incomplete=True)
    assert len(calls) == len(router.attempts) == 2
    assert calls[0]['timeout_seconds'] <= 55
    assert router.attempts[1].reasoning_enabled is False
    assert time.monotonic() < deadline


@pytest.mark.asyncio
@pytest.mark.parametrize('streaming', [False, True])
async def test_recovery_sends_explicit_thinking_off_and_accounts_both_http_calls(monkeypatch, streaming):
    import json
    from backend.app.core.config import settings_context
    from backend.app.providers.client import LLMClient

    settings = research_settings(get_settings(), 'deep', deep_research=True)
    settings.mock_providers = False
    sent = []
    real_client = httpx.AsyncClient

    def handler(request):
        sent.append(json.loads(request.content))
        finish = 'length' if len(sent) == 1 else 'stop'
        content = '{' if len(sent) == 1 else '{"answer_draft":{"claims":[],"disposition":"abstained"}}'
        usage = {'prompt_tokens': 100, 'completion_tokens': 6144 if len(sent) == 1 else 100}
        if streaming:
            chunk = {'choices': [{'delta': {'content': content}, 'finish_reason': finish}], 'usage': usage}
            return httpx.Response(200, text='data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={'choices': [{'message': {'content': content}, 'finish_reason': finish}], 'usage': usage})

    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    router = ModelRouter(settings=settings)
    with settings_context(settings):
        result = await generate_reliably(router, LLMClient(), [{'role': 'user', 'content': 'Read sources'}], None,
            time.monotonic() + 80, stage='draft0', output_token_cap=6000, recover_incomplete=True,
            on_chunk=(lambda *_: None) if streaming else None)
    assert result['answer_draft'].claims == []
    assert len(sent) == len(router.attempts) == 2
    assert sent[0]['thinking']['type'] == 'enabled'
    assert sent[1]['chat_template_kwargs']['enable_thinking'] is False
    assert 'thinking' not in sent[1] and sent[1]['max_tokens'] == 6000
    assert sum(a.output_tokens for a in router.attempts) == 6244
