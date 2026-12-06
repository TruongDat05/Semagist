"""Research modes share evidence admission, provenance, budgets and durable history."""
import hashlib
import json
import time
import pytest
from httpx import AsyncClient, ASGITransport
from pydantic import ValidationError

from backend.app.main import app
from backend.app.agent.schemas import AgentRunRequest
from backend.app.agent.research import (research_settings, request_fingerprint_payload,
    external_span, supplemental_sources, should_search)
from backend.app.agent.scope import ResearchPlan
from backend.app.core.config import get_settings


def store(paper_id='paper', owner='owner', text='Scaled attention uses query and key vectors to weight values.', title='Attention Study'):
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.cache.paper_store import store_paper_and_chunks
    paras = [ParagraphInput(id='p1',section_id='s',section_path='Method',text=text)]
    req = PaperIngestRequest(title=title,arxiv_id='1706.03762',version='v7',canonical_url='https://arxiv.org/html/1706.03762v7',paragraphs=paras)
    chunks = chunk_paper(paras,paper_id=paper_id)
    store_paper_and_chunks(paper_id,owner,req,'hash-'+paper_id,chunks,True,True)
    return chunks


def test_default_requests_retain_historical_fingerprint_and_validate_options():
    req = AgentRunRequest(request_id='r',paper_id='p',question='Explain attention')
    expected = req.model_dump(exclude={'request_id','research_mode','response_depth','external_search','comparison_paper_ids','deep_research'})
    assert request_fingerprint_payload(req) == expected
    deep = req.model_copy(update={'response_depth':'deep'})
    assert request_fingerprint_payload(deep)['response_depth'] == 'deep'
    with pytest.raises(ValidationError):
        AgentRunRequest(request_id='r',paper_id='p',question='x',research_mode='invent_citations')
    with pytest.raises(ValidationError):
        AgentRunRequest(request_id='r',paper_id='p',question='x',comparison_paper_ids=['1','2','3','4'])


def test_depth_controls_are_bounded_without_model_switch_or_mutating_defaults():
    settings = get_settings()
    concise,standard,deep = [research_settings(settings,d) for d in ('concise','standard','deep')]
    assert concise.answering.draft_max_output_tokens < standard.answering.draft_max_output_tokens < deep.answering.draft_max_output_tokens
    assert all(s.models.generator == settings.models.generator and s.answering.max_recovery_rounds == 1 for s in (concise,standard,deep))
    assert all(s.limits.model_context_tokens == settings.limits.model_context_tokens for s in (concise,standard,deep))
    assert settings.answering.draft_max_output_tokens == 3072


def test_external_toggle_and_mode_guide_actual_search_decision():
    plan = ResearchPlan(scope='paper')
    req = AgentRunRequest(request_id='r',paper_id='p',question='Explain attention')
    assert not should_search(req,plan)
    assert should_search(req.model_copy(update={'research_mode':'literature_review'}),plan)
    assert should_search(req.model_copy(update={'external_search':'on'}),plan)
    assert not should_search(req.model_copy(update={'external_search':'off'}),ResearchPlan(scope='literature',query='efficient attention'))


@pytest.mark.asyncio
async def test_explicit_search_and_alternative_queries_reach_discovery_with_a_workflow(monkeypatch):
    from backend.app.retrieval.scholarly import ScholarlyPaper
    calls = []
    async def search(query, **kwargs):
        calls.append(query)
        n = len(calls)
        return [ScholarlyPaper(paper_id=f'arxiv:2205.1413{n}', title=f'Attention mechanism {n}',
            abstract='Attention memory algorithm.', url=f'https://arxiv.org/abs/2205.1413{n}')]
    monkeypatch.setattr('backend.app.retrieval.scholarly.search_external_scholarly', search)
    req = AgentRunRequest(request_id='r', paper_id='p', question='Find papers to extend attention.', external_search='on')
    plan = ResearchPlan(scope='paper', skills=['ideas'], query='attention memory',
        external_queries=['attention hardware', 'attention sparsity'])
    spans, _ = await supplemental_sources(req, plan, 'owner', 'r', time.monotonic()+30,
        lambda e:None, workflow=plan.workflow(req.question))
    assert set(calls) == {'attention memory', 'attention hardware', 'attention sparsity'}
    assert len({s.paper_id for s in spans}) == 3
    calls.clear()
    await supplemental_sources(req.model_copy(update={'external_search':'off'}), plan, 'owner', 'r',
        time.monotonic()+30, lambda e:None, workflow=plan.workflow(req.question))
    assert not calls


@pytest.mark.asyncio
async def test_deep_discovery_reranks_the_query_union_before_admitting_papers(monkeypatch):
    from backend.app.retrieval.scholarly import ScholarlyPaper
    queries, reranks = [], []
    async def search(query, **kw):
        queries.append(query)
        start = 0 if query == 'graph memory' else 4
        return [ScholarlyPaper(paper_id=f'arxiv:2205.1413{i}', title=f'Graph mechanism {i}',
            abstract='Graph neighborhood sampling memory.', url=f'https://arxiv.org/abs/2205.1413{i}')
            for i in range(start, start+4)]
    async def rerank(self, query, documents):
        reranks.append((query, documents))
        return [(i, float(i)) for i in range(len(documents)-1,-1,-1)]
    monkeypatch.setattr('backend.app.retrieval.scholarly.search_external_scholarly', search)
    monkeypatch.setattr('backend.app.providers.client.RetrievalClient.rerank', rerank)
    req = AgentRunRequest(request_id='r', paper_id='p', question='Find useful graph extensions.', deep_research=True)
    plan = ResearchPlan(scope='literature', skills=['ideas'], query='graph memory',
        external_queries=['graph sampling'], resolved_question='Reduce graph training memory')
    spans, _ = await supplemental_sources(req, plan, 'owner', 'r', time.monotonic()+30,
        lambda e:None, workflow=plan.workflow(req.question))
    assert len(reranks) == 1 and reranks[0][0] == plan.resolved_question
    assert len(reranks[0][1]) == 8 and len(spans) == 6
    assert spans[0].source_title == 'Graph mechanism 7'
    assert spans[1].source_title == 'Graph mechanism 3'


@pytest.mark.asyncio
async def test_external_api_snapshots_are_audited_and_keep_distinct_provenance():
    from backend.app.retrieval.scholarly import ScholarlyPaper
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.core.schemas import EvidenceResult
    from backend.app.agent.self_healing import run_answering
    chunks = store()
    paper = ScholarlyPaper(paper_id='arxiv:2205.14135',title='API-returned attention paper',authors=['Source Author'],year=2022,
        abstract='The algorithm reduces memory transfers using exact attention.',url='https://arxiv.org/abs/2205.14135')
    extra = external_span(paper,'owner')
    async def retrieve(**kw):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',evidence=group_chunks_by_parent([(chunks[0],1)]))
    with pytest.raises(ValueError,match='another owner'):
        await run_answering('r','paper','owner','Compare',chunks=chunks,source_version='v7',retrieve=retrieve,
            supplemental_spans=[extra.model_copy(update={'owner_id':'someone-else'})])
    result = await run_answering('r','paper','owner','Compare these sources',chunks=chunks,source_version='v7',retrieve=retrieve,
        supplemental_spans=[extra],research_mode='compare',response_depth='standard',settings=research_settings(get_settings(),'standard'))
    assert result.answering_metadata.verification_state == 'verified'
    assert any(extra.parent_passage_id in block.evidence_ids for block in result.answer_blocks)
    external = next(e for e in result.evidence if e.source_type == 'external')
    assert external.source_url == paper.url and external.source_title == paper.title
    assert external.paper_id != result.paper_id
    assert 'abstract' in result.limitations.lower()
    assert extra.text_hash == hashlib.sha256(extra.text.encode()).hexdigest()


@pytest.mark.asyncio
async def test_external_outage_never_injects_fixture_and_off_never_searches(monkeypatch):
    calls=[]
    async def unavailable(*args,**kw):
        calls.append(args); return []
    monkeypatch.setattr('backend.app.retrieval.scholarly.search_external_scholarly',unavailable)
    req=AgentRunRequest(request_id='r',paper_id='p',question='Find related attention papers',external_search='on')
    spans,notices=await supplemental_sources(req,ResearchPlan(scope='literature',query='efficient attention'),'owner','r',time.monotonic()+30,lambda e:None)
    assert not spans and calls and 'unavailable' in notices[0]
    calls.clear()
    spans,_=await supplemental_sources(req.model_copy(update={'external_search':'off'}),ResearchPlan(scope='literature',query='efficient attention'),'owner','r',time.monotonic()+30,lambda e:None)
    assert not spans and not calls


@pytest.mark.asyncio
async def test_related_search_excludes_supplied_papers_and_duplicate_versions(monkeypatch):
    from backend.app.retrieval.scholarly import OFFLINE_FIXTURE_PAPERS
    store()
    opened = OFFLINE_FIXTURE_PAPERS[0].model_copy(update={'paper_id':'arxiv:1706.03762v5'})
    related = OFFLINE_FIXTURE_PAPERS[1]
    duplicate = related.model_copy(update={'paper_id':related.paper_id+'v2'})
    async def search(*args,**kwargs):
        return [opened,related,duplicate,OFFLINE_FIXTURE_PAPERS[2]]
    monkeypatch.setattr('backend.app.retrieval.scholarly.search_external_scholarly',search)
    req = AgentRunRequest(request_id='r',paper_id='paper',question='Find related attention papers',external_search='on')
    spans,_ = await supplemental_sources(req,ResearchPlan(scope='literature',query='efficient attention'),
        'owner','r',time.monotonic()+30,lambda event:None)
    assert [span.paper_id for span in spans] == [related.paper_id,OFFLINE_FIXTURE_PAPERS[2].paper_id]


@pytest.mark.asyncio
async def test_comparison_owner_check_and_namespaced_duplicate_paragraph_ids():
    store('main')
    store('second',text='The alternative uses a local window with task-specific global positions.',title='Window Attention')
    store('private','someone-else')
    req=AgentRunRequest(request_id='r',paper_id='main',question='Compare attention mechanisms',comparison_paper_ids=['second'])
    spans,_=await supplemental_sources(req,ResearchPlan(scope='paper'),'owner','r',time.monotonic()+30,lambda e:None)
    assert spans and spans[0].parent_passage_id != 'p1'
    assert spans[0].paper_id == 'second' and spans[0].source_type == 'comparison'
    assert spans[0].source_title == 'Window Attention'
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        res=await client.post('/api/v1/agent/runs',json=req.model_copy(update={'comparison_paper_ids':['private']}).model_dump(),headers={'Authorization':'Bearer owner'})
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_checked_blocks_stream_after_durability_and_options_restore():
    from backend.app.agent.runs import create_or_get_run,_active_run_tasks,register_run_listener,unregister_run_listener,get_run
    from backend.app.user_state import conversation_detail
    store()
    req=AgentRunRequest(request_id='stream',paper_id='paper',question='Explain the attention mechanism',research_mode='explain',response_depth='deep',external_search='off')
    start,_,_=await create_or_get_run(req,'owner')
    queue,_=register_run_listener('owner',start.run_id)
    await _active_run_tasks['owner',start.run_id]
    events=[]
    while not queue.empty(): events.append(queue.get_nowait())
    unregister_run_listener('owner',start.run_id,queue)
    blocks=[e for e in events if e['type']=='answer_block']
    assert blocks and all(e['verified'] for e in blocks)
    assert any(e['type']=='delta' for e in events)
    final=get_run(start.run_id,'owner')
    assert [e['block'] for e in blocks] == [b.model_dump(mode='json') for b in final.answer_blocks]
    assert events[-1]['type'] == 'done' and final.response_depth == 'deep'
    history=conversation_detail('owner',start.chat_id)
    assert history['messages'][-1]['researchOptions']['research_mode'] == 'explain'


@pytest.mark.asyncio
async def test_edit_branch_preserves_prefix_originals_and_owner_boundaries():
    from backend.app.agent.runs import create_or_get_run,_active_run_tasks
    from backend.app.user_state import conversation_detail
    store()
    first,_,_=await create_or_get_run(AgentRunRequest(request_id='1',paper_id='paper',question='Explain attention'),'owner')
    await _active_run_tasks['owner',first.run_id]
    second,_,_=await create_or_get_run(AgentRunRequest(request_id='2',paper_id='paper',question='What assumptions apply?',chat_id=first.chat_id),'owner')
    await _active_run_tasks['owner',second.run_id]
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        url='/api/v1/account/chats/'+first.chat_id+'/branch'
        denied=await client.post(url,json={'before_run_id':second.run_id},headers={'Authorization':'Bearer other'})
        assert denied.status_code == 404
        branch=await client.post(url,json={'before_run_id':second.run_id},headers={'Authorization':'Bearer owner'})
        assert branch.status_code == 200
    original=conversation_detail('owner',first.chat_id)
    fork=conversation_detail('owner',branch.json()['chat_id'])
    assert len(original['messages']) == 4 and len(fork['messages']) == 2
    assert fork['messages'][0]['content'] == original['messages'][0]['content']
    assert fork['messages'][1]['answerBlocks'] == original['messages'][1]['answerBlocks']
    assert fork['messages'][0]['id'] != original['messages'][0]['id']


def test_proposal_transport_resolves_only_declared_factual_roots():
    from backend.app.providers.client import parse_stage_content
    claims=[dict(claim_id='fact',text='The source has a constraint.',kind='finding'),
        dict(claim_id='idea',text='We could test a change.',kind='proposal',basis_claim_ids=['fact']),
        dict(claim_id='test',text='A proposed ablation could evaluate the change.',kind='proposal',basis_claim_ids=['idea'])]
    parsed=parse_stage_content(json.dumps({'answer_draft':{'claims':claims}}),'draft0')['answer_draft']
    assert parsed.claims[-1].basis_claim_ids == ['fact']
    claims[-1]['basis_claim_ids']=['missing']
    with pytest.raises(RuntimeError):parse_stage_content(json.dumps({'answer_draft':{'claims':claims}}),'draft0')
    claims[-1]['basis_claim_ids']=['idea'];claims[1]['basis_claim_ids']=['test']
    with pytest.raises(RuntimeError):parse_stage_content(json.dumps({'answer_draft':{'claims':claims}}),'draft0')


def test_bounded_attention_calculation_is_explicit_and_row_wise():
    import numpy as np
    from backend.app.agent.research import compute_attention,illustrative_attention_span,requests_numerical_example
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    result=compute_attention([[1,0],[0,1]],[[1,0],[0,1]],[[1,2],[3,4]])
    assert np.allclose(result['weights'],[[.66976155,.33023845],[.33023845,.66976155]])
    assert np.allclose(result['output'],[[1.6604769,2.6604769],[2.3395231,3.3395231]])
    with pytest.raises(ValueError):compute_attention([[float('nan')]],[[1]],[[1]])
    with pytest.raises(ValueError):compute_attention([[1,2]],[[1]],[[1]])
    chunks=store(text='$Attention(Q,K,V)=softmax(QK^T/sqrt(d_k))V$.')
    view=pack_evidence(group_chunks_by_parent([(chunks[0],1)]),chunks=chunks,paper_id='paper',owner_id='owner',source_version='v7',config=get_settings().answering)
    assert illustrative_attention_span('Explain attention',view,'owner','paper') is None
    assert not requests_numerical_example('Explain attention without a numerical example')
    assert illustrative_attention_span('A numerical example with Q=[[9,2]]',view,'owner','paper') is None
    span=illustrative_attention_span('Show a small numerical attention example',view,'owner','paper')
    assert span.source_type=='calculation' and span.paper_id=='paper'
    assert 'not an experiment' in span.text and 'Premise: scaled dot-product attention in source passage p1' in span.text
    assert '[1.6604769, 2.6604769]' in span.text


def test_cross_paper_context_admission_does_not_starve_later_selected_sources():
    from backend.app.core.schemas import PassageChunk
    from backend.app.retrieval.context import make_span, pack_evidence, merge_source_views, view_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks = [PassageChunk(passage_id=f'p{i}',parent_passage_id=f'p{i}',paper_id='main',
        section_id='method',section_path='Method',paragraph_order=i,text=f'Current source fact {i}.',
        offset_start=0,offset_end=len(f'Current source fact {i}.'),locator={'element_id':f'p{i}'}) for i in range(4)]
    config = get_settings().answering.model_copy(update={'max_unique_parent_evidence':4})
    current = pack_evidence(group_chunks_by_parent([(chunk,1) for chunk in chunks]),chunks=chunks,
        paper_id='main',owner_id='owner',source_version='v1',config=config)
    extra = []
    for paper in ('comparison-a','comparison-b','comparison-c'):
        for i in range(3):
            chunk = chunks[i].model_copy(update={'paper_id':paper,'parent_passage_id':f'{paper}-p{i}'})
            extra.append(make_span(chunk,paper,'owner','v1').model_copy(update={'source_type':'comparison'}))
    merged = merge_source_views(current,extra,config=config)
    assert [span.paper_id for span in merged.spans] == ['main','comparison-a','comparison-b','comparison-c']
    assert merged.truncated and len(merged.parent_ids) == 4
    assert {item.paper_id for item in view_evidence(merged)} == {'main','comparison-a','comparison-b','comparison-c'}
    assert merge_source_views(current,[],config=config).context_hash == current.context_hash


def test_external_sources_and_current_paper_share_context_with_exact_provenance():
    from backend.app.retrieval.scholarly import OFFLINE_FIXTURE_PAPERS
    from backend.app.retrieval.context import pack_evidence, merge_source_views
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks = store()
    config = get_settings().answering.model_copy(update={'max_unique_parent_evidence':3})
    current = pack_evidence(group_chunks_by_parent([(chunks[0],1)]),chunks=chunks,paper_id='paper',
        owner_id='owner',source_version='v7',config=config)
    sources = [external_span(paper,'owner') for paper in OFFLINE_FIXTURE_PAPERS[:3]]
    merged = merge_source_views(current,sources+[sources[0]],config=config)
    assert [span.span_id for span in merged.spans] == [current.spans[0].span_id,sources[0].span_id,sources[1].span_id]
    assert merged.truncated
    for span in merged.spans:
        assert span.text_hash == hashlib.sha256(span.text.encode()).hexdigest()


def test_comparison_admits_abstract_and_complementary_core_mechanism_before_appendix_hits():
    from backend.app.core.schemas import PassageChunk
    from backend.app.agent.research import comparison_context_chunks
    rows = [
        ('abstract','Abstract','The method combines local transport with global memory to reduce computational cost.'),
        ('method.local','Local Transport','Local transport reduces computational complexity and memory access per token.'),
        ('method.global','Global Memory','Global memory connects every token to a fixed number of shared positions.'),
        ('appendix.kernel','Kernel Details','A computational complexity and memory access comparison of GPU kernels.'),
        ('related.comparison','Other Methods','Other papers compare computational complexity and memory access.'),
    ]
    chunks = [PassageChunk(passage_id=f'p{i}',parent_passage_id=f'p{i}',paper_id='comparison',
        section_id=section,section_path=heading,paragraph_order=i,text=text,offset_start=0,
        offset_end=len(text),locator={'element_id':f'p{i}'}) for i,(section,heading,text) in enumerate(rows)]
    sections = [dict(section_id='appendix',path='Appendix A'),dict(section_id='related',path='Related Work')]
    selected = comparison_context_chunks(chunks,[chunks[3],chunks[4],chunks[1]],
        'compare computational complexity and memory access',sections)
    assert [chunk.parent_passage_id for chunk in selected] == ['p0','p1','p2']
    assert all(chunk in chunks for chunk in selected)
    measured = comparison_context_chunks(chunks,[chunks[3],chunks[4],chunks[1]],
        'compare computational complexity and memory access',sections,
        question='Compare the core mechanisms and measured hardware results.')
    assert [chunk.parent_passage_id for chunk in measured] == ['p1','p2','p3']


def test_bounded_comparison_context_keeps_three_spans_per_comparison_before_extra_current_hits():
    from backend.app.core.schemas import PassageChunk
    from backend.app.retrieval.context import make_span,pack_evidence,merge_source_views
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    config = get_settings().answering
    chunks = [PassageChunk(passage_id=f'p{i}',parent_passage_id=f'p{i}',paper_id='main',section_id='s',
        section_path='Method',paragraph_order=i,text=f'Source fact {i}.',offset_start=0,
        offset_end=len(f'Source fact {i}.'),locator={'element_id':f'p{i}'}) for i in range(5)]
    current = pack_evidence(group_chunks_by_parent([(chunk,1) for chunk in chunks]),chunks=chunks,
        paper_id='main',owner_id='owner',source_version='v1',config=config)
    extra = []
    for paper in ('comparison-a','comparison-b'):
        for i in range(3):
            chunk = chunks[i].model_copy(update={'paper_id':paper,'parent_passage_id':f'{paper}-p{i}'})
            extra.append(make_span(chunk,paper,'owner','v1').model_copy(update={'source_type':'comparison'}))
    merged = merge_source_views(current,extra,config=config)
    assert len(merged.parent_ids) == 8 and merged.truncated
    assert [span.paper_id for span in merged.spans].count('main') == 2
    assert all([span.paper_id for span in merged.spans].count(paper) == 3 for paper in ('comparison-a','comparison-b'))


def test_list_owned_ready_papers_enforces_owner_ttl_and_preserves_versions():
    from backend.app.cache.paper_store import list_owned_ready_papers, store_paper_and_chunks
    from backend.app.core.db import transaction
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput
    from backend.app.retrieval.chunking import chunk_paper

    def _put(pid, owner, arxiv_id, ver, lexical_ready=True):
        paras = [ParagraphInput(id='p1', section_id='s', section_path='Abstract', text=f'Content {pid}')]
        req = PaperIngestRequest(title=f'Title {pid}', arxiv_id=arxiv_id, version=ver,
                               canonical_url=f'https://arxiv.org/html/{arxiv_id}{ver}', paragraphs=paras)
        store_paper_and_chunks(pid, owner, req, f'hash-{pid}', chunk_paper(paras, paper_id=pid), lexical_ready=lexical_ready)

    _put('2106.09685v1', 'owner-a', '2106.09685', 'v1')
    _put('2106.09685v2', 'owner-a', '2106.09685', 'v2')
    _put('expired_p', 'owner-a', '1512.03385', 'v1')
    _put('unready_p', 'owner-a', '1706.03762', 'v7', lexical_ready=False)
    _put('other_p', 'owner-b', '2005.11401', 'v4')

    with transaction() as conn:
        conn.execute(
            "UPDATE paper_artifacts SET expires_at = ? WHERE artifact_id = (SELECT artifact_id FROM papers WHERE paper_id='expired_p')",
            (time.time() - 60,),
        )

    listed = list_owned_ready_papers('owner-a', exclude_paper_ids=('2106.09685v1',))
    ids = [item['status'].paper_id for item in listed]
    assert '2106.09685v2' in ids
    assert '2106.09685v1' not in ids
    assert 'expired_p' not in ids and 'unready_p' not in ids and 'other_p' not in ids
