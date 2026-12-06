"""A missing judge dimension is a grading failure, never an answer score of zero."""
import json

import httpx
import pytest

from research.evaluation.brd_judge import _call_judge_llm


@pytest.mark.asyncio
async def test_judge_retries_missing_applicable_dimensions_and_retains_attempt_usage(tmp_path):
    valid = {'fact_scores': [], 'dimensions': dict(supported_premise=2, concrete_mechanism=2,
        testability_falsification=2, suitable_comparison_control=2, feasibility_tradeoffs=2)}
    invalid = {'fact_scores': [], 'dimensions': dict(accuracy=2, completeness=2, evidence=2, behavior=2, style=2)}
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {
            'content': json.dumps(invalid if len(calls) == 1 else valid)}}],
            'usage': {'prompt_tokens': 12, 'completion_tokens': 18}})
    trace_path = tmp_path / 'judge-attempts.jsonl'
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result, used_in, used_out = await _call_judge_llm(client, 'https://provider.test/v1/chat/completions',
            'test-key', 'judge-model', {'case_id':'idea', 'gold':{'case_type':'ideas_experiment',
                'overall_answerability':'answerable', 'expected_facts':[]}}, trace_path=trace_path)
    assert result == valid
    assert len(calls) == 2
    assert (used_in, used_out) == (24, 36)
    traces = [json.loads(line) for line in trace_path.read_text().splitlines()]
    assert len(traces) == 2 and traces[0]['error'] and not traces[1]['error']
    assert traces[0]['raw_response'] == invalid
    assert 'test-key' not in trace_path.read_text()
