import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.app.agent.scope import ResearchPlan, plan_research
from backend.app.agent.skills import resolve_workflow


def test_mixed_intent_loads_relevant_skills_and_respects_brevity():
    plan = ResearchPlan(scope='paper', skills=['derive', 'experiments', 'derive'], depth='deep')
    workflow = plan.workflow('Briefly derive the bound and design a test for its tightness.')
    assert workflow.skills == ('derive', 'experiments')
    assert workflow.depth == 'concise'
    assert workflow.allows_proposals
    assert not workflow.needs_external
    assert 'intermediate equations' in workflow.guidance
    assert 'isolated ablations' in workflow.guidance
    assert 'read scope' not in workflow.guidance


def test_legacy_plan_resolves_followup_from_prior_referent():
    workflow = resolve_workflow('Et le deuxième ?', resolved_question='Derive the second inequality.')
    assert workflow.skills == ('derive',)
    assert workflow.depth == 'deep'
    assert not workflow.allows_proposals


def test_extension_request_can_compose_literature_comparison_ideas_and_experiments():
    plan = ResearchPlan(scope='literature', query='long sequence attention',
        skills=['literature_review','compare','ideas','experiments'])
    workflow = plan.workflow('Find extension papers and design a falsifiable experiment.')
    assert len(workflow.skills) == 4 and workflow.allows_proposals and workflow.needs_external


@pytest.mark.parametrize('fields', [
    {'skills': ['unsupported']},
    {'paper_facets': ['objective', 'proof', 'evaluation', 'limitation']},
    {'external_targets': ['2205.14135', '2307.08691', '1706.03762', '2004.05150', '2001.04451', 'a', 'b']},
])
def test_scope_validates_tool_input_budget(fields):
    with pytest.raises(ValidationError):
        ResearchPlan(scope='paper', **fields)


@pytest.mark.asyncio
async def test_scope_uses_semantic_plan_and_exact_external_lookup(monkeypatch):
    async def classify(router, gateway, messages, tools, deadline, **kwargs):
        message = messages[-1]['content']
        assert 'FlashAttention-2' in message and '2307.08691' in message
        assert 'Selected research mode' not in message
        assert 'one primary skill' in messages[0]['content']
        return {'research_plan': {'scope': 'literature', 'skills': ['compare'], 'depth': 'deep',
                                  'external_targets': [' 2307.08691 ', '1706.03762', 'Longformer', 'Reformer'],
                                  'paper_facets': ['I/O complexity', 'sequence length benchmark']}}

    monkeypatch.setattr('backend.app.agent.scope.generate_bounded', classify)
    monkeypatch.setattr('backend.app.agent.scope.record_router_attempts', lambda *args, **kwargs: None)
    req = SimpleNamespace(
        question='Compare this with FlashAttention-2 (2307.08691), the Transformer (1706.03762), Longformer and Reformer.',
        history=[], images=[], comparison_paper_ids=[], research_mode='ideas', external_search='auto',
    )
    plan = await plan_research(req, 'FlashAttention', SimpleNamespace(attempts=[]), SimpleNamespace(),
                               time.monotonic() + 1, 'owner', 'run')
    assert plan.external_targets == ['2307.08691', '1706.03762', 'Longformer', 'Reformer']
    assert plan.paper_facets == ['I/O complexity', 'sequence length benchmark']
    workflow = plan.workflow(req.question)
    assert workflow.skills == ('compare',)
    assert workflow.needs_external
    assert not workflow.allows_proposals


def test_skill_conditioned_prompts_stay_modular_and_exclude_unrelated_rules():
    from backend.app.agent.prompts import build_draft_prompt, build_audit_prompt
    derive_draft = build_draft_prompt(['derive'], 'analysis')
    assert 'SKILL [Derive]' in derive_draft
    assert 'SKILL [Ideas]' not in derive_draft
    assert 'SKILL [Experiments]' not in derive_draft
    exp_audit = build_audit_prompt(['experiments'], 'ideas')
    assert 'AUDIT [Experiments]' in exp_audit
    assert 'AUDIT [Derive]' not in exp_audit


@pytest.mark.asyncio
async def test_deep_recovery_does_not_falsely_trip_context_byte_limit():
    from backend.app.agent.self_healing import run_answering
    from backend.app.agent.research import research_settings
    from backend.app.agent.schemas import DraftAnswer, VerificationReport
    from backend.app.core.config import get_settings
    from backend.app.core.schemas import EvidenceResult, PassageChunk, SourceLocation
    from backend.app.retrieval.hybrid import group_chunks_by_parent

    long_body = 'Attention mechanism detail. ' * 25
    chunks = [
        PassageChunk(
            passage_id=f'p{i}', parent_passage_id=f'p{i}', paper_id='paper',
            section_id='s', section_path='Method', paragraph_order=i,
            text=f'Fact {i}: {long_body}', locator=SourceLocation(element_id=f'p{i}'),
            offset_start=0, offset_end=len(f'Fact {i}: {long_body}'),
        )
        for i in range(6)
    ]

    class RecoveryGateway:
        def __init__(self):
            self.calls = []

        async def generate_step(self, *, messages, **kw):
            data = self.stage_payload
            stage = self.expected_stage
            self.calls.append(stage)
            if stage in {'draft0', 'correction1'}:
                claims = [
                    dict(claim_id='c1', text='Fact 0 holds.', evidence_ids=['p0'], kind='finding'),
                    dict(claim_id='c2', text='**Research hypothesis** test plan.', evidence_ids=['p0'], kind='proposal', basis_claim_ids=['c1']),
                ]
                return dict(answer_draft=DraftAnswer(claims=claims, disposition='answered'), usage=dict(input_tokens=1500, output_tokens=900))
            spans = data['view']['spans']
            q = [dict(passage_id=spans[0]['parent_passage_id'], span_id=spans[0]['span_id'], quote='Fact 0:', start=0, end=7)]
            claims = [
                dict(
                    claim_id=c['claim_id'], verdict='supported',
                    aspect_ids=['a1'] if c['claim_id'] == 'c1' else ([] if stage == 'audit0' else ['a2']),
                    quotes=q,
                )
                for c in data['draft']['claims']
            ]
            if stage == 'audit0':
                aspects = [
                    dict(aspect_id='a1', text='Motivation', evidence_sufficiency='sufficient', answer_coverage='complete', claim_ids=['c1'], quotes=q),
                    dict(aspect_id='a2', text='Variance control', evidence_sufficiency='sufficient', answer_coverage='missing', claim_ids=[], quotes=q, missing_detail='Add variance control'),
                ]
                return dict(verification_report=VerificationReport(draft_hash=data['draft_hash'], context_hash=data['view']['context_hash'], aspects=aspects, claims=claims), usage=dict(input_tokens=2200, output_tokens=800))
            aspects = [
                dict(aspect_id='a1', text='Motivation', evidence_sufficiency='sufficient', answer_coverage='complete', claim_ids=['c1'], quotes=q),
                dict(aspect_id='a2', text='Variance control', evidence_sufficiency='sufficient', answer_coverage='complete', claim_ids=['c2'], quotes=q),
            ]
            return dict(verification_report=VerificationReport(draft_hash=data['draft_hash'], context_hash=data['view']['context_hash'], aspects=aspects, claims=claims), usage=dict(input_tokens=2200, output_tokens=800))

    async def retrieve(**kw):
        return EvidenceResult(request_id='r', paper_id='paper', status='ok', retrieval_mode='B4',
                              evidence=group_chunks_by_parent([(c, 1.0) for c in chunks]))

    deep_settings = research_settings(get_settings(), 'deep')
    gw = RecoveryGateway()
    res = await run_answering(
        'r', 'paper', 'owner', 'Design a controlled experiment.',
        chunks=chunks, source_version='v1', retrieve=retrieve, gateway=gw,
        settings=deep_settings, response_intent='ideas',
        workflow=ResearchPlan(scope='paper', skills=['experiments'], depth='deep').workflow('Design a controlled experiment.'),
    )
    assert gw.calls == ['draft0', 'audit0', 'correction1', 'audit1']
    assert res.answering_metadata.stop_reason == 'corrected'
    assert res.status.value == 'completed'


def test_repair_math_json_preserves_latex_punctuation_escapes():
    """Ensure LaTeX punctuation commands like \\%, \\|, \\, parse cleanly in JSON payloads."""
    import json
    from backend.app.providers.client import repair_math_json

    raw = '{"text": "Error drops by $5\\%$ and $\\|q\\|_2 \\, \\; \\:$ holds.", "val": "$\\alpha + \\beta$"}'
    parsed = json.loads(repair_math_json(raw))
    assert parsed["val"] == "$\\alpha + \\beta$"
    assert "$5\\%$" in parsed["text"]
    assert "\\|q\\|_2" in parsed["text"]


def test_modular_skill_prompts_include_only_active_skills():
    """Verify build_draft_prompt and build_audit_prompt compose core instructions with selected skill modules."""
    from backend.app.agent.prompts import build_audit_prompt, build_draft_prompt

    derive_draft = build_draft_prompt(["derive"], response_intent="analysis")
    assert "SKILL [Derive]" in derive_draft
    assert "SKILL [Experiments]" not in derive_draft
    assert "proposal" not in derive_draft.splitlines()[-1].lower() or "NEVER emit" in derive_draft

    exp_audit = build_audit_prompt(["experiments"], response_intent="ideas")
    assert "AUDIT [Experiments]" in exp_audit
    assert "basis_claim_ids" in exp_audit
    assert "AUDIT [Literature Review]" not in exp_audit
