"""Provider and evidence delivery regressions for Deep Research."""
import time
import httpx
import pytest
from backend.app.core.config import get_settings, settings_context
from backend.app.agent.research import research_settings
from backend.app.agent.model_router import ModelRouter, generate_bounded
from backend.app.providers.client import LLMClient


def test_compact_audit_references_expand_to_exact_stage_bound_source_quotes():
    import hashlib, json
    from backend.app.agent.schemas import DraftAnswer, EvidenceSpan, EvidenceView
    from backend.app.agent.verification import draft_hash, validate_report
    from backend.app.providers.client import parse_stage_content
    from backend.app.retrieval.context import audit_quote_bindings
    text = 'The controlled experiment reports 4.49 percent validation error.'
    span = EvidenceSpan(span_id='s',parent_passage_id='p',paper_id='paper',owner_id='owner',
        source_version='v1',offset_start=0,offset_end=len(text),text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),locator={})
    view = EvidenceView(spans=[span],context_hash='0'*64,token_estimate=0)
    draft = DraftAnswer(claims=[{'claim_id':'c1','text':text,'evidence_ids':['p']}])
    bindings = {'draft_hash':draft_hash(draft),'context_hash':view.context_hash,
                'quote_refs':audit_quote_bindings(view.spans)}
    raw = {'claims':[{'claim_id':'c1','verdict':'supported','quote_refs':['e1']}],
        'aspects':[{'aspect_id':'a1','text':'Reported error','evidence_sufficiency':'sufficient',
            'answer_coverage':'complete','claim_ids':['c1'],'quote_refs':['e1']}]}
    report = parse_stage_content(json.dumps({'verification_report':raw}),'audit0',bindings)['verification_report']
    checked = validate_report(report,draft,view)
    quote = checked.claims[0].quotes[0]
    assert quote.passage_id == 'p' and quote.span_id == 's' and quote.quote == text
    assert text[quote.start:quote.end] == quote.quote
    wrong_view = view.model_copy(update={'spans':[span.model_copy(update={'owner_id':'foreign'})]})
    with pytest.raises(ValueError):
        validate_report(parse_stage_content(json.dumps({'verification_report':raw}),'audit0',bindings)['verification_report'],draft,wrong_view)
    for refs in [['e999'], ['q_unknown']]:
        bad = json.loads(json.dumps(raw)); bad['claims'][0]['quote_refs'] = refs
        with pytest.raises(RuntimeError):
            parse_stage_content(json.dumps({'verification_report':bad}),'audit0',bindings)


def test_literal_table_row_in_quote_id_resolves_only_an_exact_unique_source_selection():
    import hashlib
    from backend.app.agent.schemas import EvidenceSpan, EvidenceView, EvidenceQuote
    from backend.app.agent.verification import validate_quote
    text = 'Table: top-5 error on validation.\n| ResNet-152 | 19.38 | 4.49 |'
    span = EvidenceSpan(span_id='s', parent_passage_id='p', paper_id='paper', owner_id='owner',
        source_version='v1', offset_start=0, offset_end=len(text), text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(), locator={})
    view = EvidenceView(spans=[span], context_hash='0'*64, token_estimate=0)
    quote = EvidenceQuote(passage_id='p', span_id='s', quote_id='| ResNet-152 | 19.38 | 4.49 |')
    assert validate_quote(quote, view) == span
    assert text[quote.start:quote.end] == quote.quote == '| ResNet-152 | 19.38 | 4.49 |'
    for bad in ['| ResNet-152 | 19.38 | 3.57 |', 'q99_deadbeef']:
        with pytest.raises(ValueError):
            validate_quote(EvidenceQuote(passage_id='p', span_id='s', quote_id=bad), view)
    with pytest.raises(ValueError):
        validate_quote(EvidenceQuote(passage_id='foreign', span_id='s', quote_id=quote.quote), view)
    repeated = text + '\n' + quote.quote
    duplicate = span.model_copy(update={'text':repeated, 'offset_end':len(repeated),
        'text_hash':hashlib.sha256(repeated.encode()).hexdigest()})
    with pytest.raises(ValueError):
        validate_quote(EvidenceQuote(passage_id='p', span_id='s', quote_id=quote.quote),
            view.model_copy(update={'spans':[duplicate]}))


@pytest.mark.asyncio
async def test_deep_audit_uses_private_stream_without_public_audit_tokens():
    from backend.app.agent.self_healing import run_answering
    from backend.app.providers.client import mock_answering_stage
    from backend.app.core.schemas import ParagraphInput, EvidenceResult
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks = chunk_paper([ParagraphInput(id='p', section_id='s', section_path='Method', order=0,
        text='The method uses bounded neighbor sampling to reduce graph memory.')], paper_id='paper')
    calls, events = [], []
    class Gateway:
        async def generate_step(self, *, on_chunk=None, **kw):
            calls.append((self.expected_stage, on_chunk is not None, kw.get('enable_reasoning', False),
                          kw.get('reasoning_budget_tokens'), kw.get('max_tokens')))
            if on_chunk is not None:
                on_chunk('PRIVATE AUDIT PAYLOAD', 'PRIVATE AUDIT PAYLOAD')
            return {**mock_answering_stage(self.expected_stage, self.stage_payload),
                    'usage':{'input_tokens':100, 'output_tokens':100}}
    async def retrieve(**kw):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',
            evidence=group_chunks_by_parent([(chunks[0],1)]))
    settings = get_settings().model_copy(deep=True)
    settings.mock_providers = False
    result = await run_answering('r','paper','owner','Explain the memory mechanism.', settings=settings,
        gateway=Gateway(), chunks=chunks, source_version='v1', retrieve=retrieve,
        deep_research=True, on_event=events.append)
    assert result.status.value == 'completed'
    assert any(stage == 'draft0' and streamed and thinking for stage, streamed, thinking, budget, cap in calls)
    assert ('audit0', True, True, 2048, 10240) in calls
    assert all('PRIVATE AUDIT' not in str(event) for event in events)


def test_recovery_query_keeps_a_missing_aspect_when_it_also_names_a_supported_claim():
    from backend.app.agent.schemas import DraftAnswer, EvidenceView, VerificationReport
    from backend.app.agent.verification import valid_recovery_queries
    draft = DraftAnswer(claims=[{'claim_id':'c1','text':'A known premise.','evidence_ids':['p']}], disposition='partial')
    report = VerificationReport(draft_hash='0'*64,context_hash='0'*64,
        aspects=[{'aspect_id':'a1','text':'Premise','evidence_sufficiency':'sufficient','answer_coverage':'complete','claim_ids':['c1']},
                 {'aspect_id':'a2','text':'Missing memory information','evidence_sufficiency':'insufficient','answer_coverage':'partial','claim_ids':['c1']}],
        claims=[{'claim_id':'c1','verdict':'supported','aspect_ids':['a1','a2']}],
        recovery_queries=[{'query_id':'q1','query':'adapter memory requirements','target_aspect_ids':['a2'],'target_claim_ids':['c1']},
            {'query_id':'q2','query':'known premise','target_aspect_ids':['a1'],'target_claim_ids':['c1']},
            {'query_id':'q3','query':'unknown aspect','target_aspect_ids':['unknown']},
            {'query_id':'q4','query':'invented 9876 measurement','target_aspect_ids':['a2']}])
    queries = valid_recovery_queries(report,draft,EvidenceView(context_hash='0'*64,token_estimate=0),'Find the memory cost.')
    assert len(queries) == 1 and queries[0].query_id == 'q1'
    assert queries[0].target_aspect_ids == ['a2'] and queries[0].target_claim_ids == []


@pytest.mark.asyncio
@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('bad_content,finish,expected_calls', [('', 'stop', 2), ('{', 'stop', 1), ('', 'length', 1)])
async def test_only_empty_stopped_provider_responses_retry_with_both_attempts_accounted(monkeypatch, streaming, bad_content, finish, expected_calls):
    import json
    from backend.app.agent.model_router import generate_reliably
    settings = research_settings(get_settings(), 'standard', deep_research=True)
    settings.mock_providers = False
    calls = []
    real_client = httpx.AsyncClient
    def handler(request):
        calls.append(request)
        content = bad_content if len(calls) == 1 else '{"answer_draft":{"claims":[],"disposition":"abstained"}}'
        reason = finish if len(calls) == 1 else 'stop'
        usage = {'prompt_tokens': 10, 'completion_tokens': 20, 'completion_tokens_details': {'reasoning_tokens': 8}}
        if streaming:
            chunks = [{'choices': [{'delta': {'content': content}, 'finish_reason': reason}], 'usage': usage}]
            return httpx.Response(200, text=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n')
        return httpx.Response(200, json={'choices': [{'message': {'content': content}, 'finish_reason': reason}], 'usage': usage})
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    router = ModelRouter(settings=settings)
    with settings_context(settings):
        call = generate_reliably(router, LLMClient(), [{'role':'user','content':'Read the evidence.'}], None,
            time.monotonic()+1200, output_token_cap=3600, stage='draft0', on_chunk=(lambda *_: None) if streaming else None)
        if expected_calls == 2:
            await call
        else:
            with pytest.raises(RuntimeError):
                await call
    assert len(calls) == len(router.attempts) == expected_calls
    assert sum(a.input_tokens for a in router.attempts) == 10 * expected_calls
    assert sum(a.output_tokens for a in router.attempts) == 20 * expected_calls
    assert sum(a.reasoning_tokens for a in router.attempts) == 8 * expected_calls
    assert all(not a.usage_estimated for a in router.attempts)
    assert not router.attempts[0].success
    if expected_calls == 2:
        assert router.attempts[0].error_type == 'provider_empty_response'
        assert router.attempts[1].success


@pytest.mark.asyncio
async def test_typed_deep_draft_requests_enforced_envelope_and_bounded_reasoning(monkeypatch):
    settings = research_settings(get_settings(), 'standard', deep_research=True)
    settings.mock_providers = False
    sent = []
    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, json, **kw):
            sent.append((json, kw))
            return httpx.Response(200, request=httpx.Request('POST', url), json={
                'choices':[{'message':{'content':'{"answer_draft":{"claims":[],"disposition":"abstained"}}'},'finish_reason':'stop'}],
                'usage':{'prompt_tokens':10,'completion_tokens':20}})
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    with settings_context(settings):
        await generate_bounded(ModelRouter(settings=settings), LLMClient(), [{'role':'user','content':'Read the evidence.'}], None,
            time.monotonic()+1200, output_token_cap=3600, stage='draft0')
    body, kwargs = sent[0]
    assert body['response_format']['type'] == 'json_schema'
    assert set(body['response_format']['json_schema']['schema']['properties']) == {'answer_draft'}
    assert body['reasoning_effort'] == 'low'
    assert body['thinking']['budget_tokens'] == 3072
    assert body['max_tokens'] == 3600 + 3072
    assert kwargs['timeout'].read <= 130


def test_evidence_delivery_leads_with_limitation_when_every_requested_aspect_is_missing():
    from backend.app.agent.schemas import DraftAnswer, EvidenceView, VerificationReport
    from backend.app.agent.verification import release_supported
    draft = DraftAnswer(claims=[{'claim_id':'c','text':'Adam uses first and second moments.','evidence_ids':['p']}], disposition='partial')
    report = VerificationReport(draft_hash='0'*64, context_hash='0'*64,
        claims=[dict(claim_id='c', verdict='supported', aspect_ids=['a'], quotes=[dict(passage_id='p',span_id='s',quote='moments')])],
        aspects=[dict(aspect_id='a',text='Exact measured training CO2 emissions', evidence_sufficiency='insufficient', answer_coverage='missing',claim_ids=['c'])])
    released = release_supported(draft, report, EvidenceView(context_hash='0'*64, token_estimate=0))
    assert released[2] == 'abstained'
    assert released[1] and 'evidence' in released[1][0].text.lower()
    assert all('Adam uses' not in b.text for b in released[1])


@pytest.mark.asyncio
async def test_split_inband_reasoning_never_reaches_public_text_stream(monkeypatch):
    import json
    settings=get_settings().model_copy(deep=True);settings.mock_providers=False
    real_client=httpx.AsyncClient
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for piece in ['<th','ink>private derivation',' still private','</think>','Visible answer [p1].']:
                yield ('data: '+json.dumps({'choices':[{'delta':{'content':piece}}]})+'\n\n').encode()
            yield b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":20}}\n\n'
            yield b'data: [DONE]\n\n'
    def handler(request):return httpx.Response(200,stream=Stream())
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:real_client(transport=httpx.MockTransport(handler),**kwargs))
    public=[]
    with settings_context(settings):
        result=await LLMClient(mock=False).stream_markdown(model=settings.models.generator,messages=[{'role':'user','content':'Answer from sources.'}],on_delta=lambda delta,text:public.append(text))
    assert result['text']=='Visible answer [p1].'
    assert public and all('private' not in text and '<th' not in text for text in public)


def test_table_evidence_delivery_keeps_rows_across_a_pdf_page_boundary():
    from backend.app.core.schemas import ParagraphInput, EvidenceItem
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.retrieval.context import pack_evidence
    paragraphs=[ParagraphInput(id='caption',section_id='page_6',section_path='Page 6',order=0,text='Table 2: Classification accuracy for the controlled test.'),
        ParagraphInput(id='rows',section_id='page_7',section_path='Page 7',order=1,text='| Method | Accuracy (%) |\n| Baseline | 48.2 |\n| Proposed | 71.6 |')]
    chunks=chunk_paper(paragraphs,paper_id='paper');hit=chunks[0]
    item=EvidenceItem(passage_id=hit.parent_passage_id,parent_passage_id=hit.parent_passage_id,paper_id='paper',rank=1,score=1,section_heading='Table 2',section_path=hit.section_path,text=hit.text,locator=hit.locator,contributing_chunks=[hit.passage_id])
    view=pack_evidence([item],chunks=chunks,paper_id='paper',owner_id='owner',source_version='v1',config=get_settings().answering,with_equation_context=True)
    assert any('48.2' in span.text and '71.6' in span.text for span in view.spans)


def test_comparison_context_delivers_the_main_algorithm_for_method_role_questions():
    from backend.app.agent.research import comparison_context_chunks
    from backend.app.core.schemas import ParagraphInput
    from backend.app.retrieval.chunking import chunk_paper
    paragraphs=[ParagraphInput(id='abstract',section_id='page_1',section_path='Page 1',order=0,text='We present an optimizer for stochastic optimization, useful for sparse optimization problems.'),
        ParagraphInput(id='intro',section_id='page_1',section_path='Page 1',order=1,text='The optimizer is a stochastic optimization method for large stochastic optimization problems.'),
        ParagraphInput(id='algorithm',section_id='page_2',section_path='Page 2',order=2,text='Algorithm 1: Compute the gradient; update the two moments; debias both estimates; update the parameters.')]
    chunks=chunk_paper(paragraphs,paper_id='optimizer')
    delivered=comparison_context_chunks(chunks,[chunks[1],chunks[0]],'optimizer stochastic optimization',[],top_k=2,question='Does the adapter replace the optimizer, or do they have different roles?')
    assert any(c.parent_passage_id=='algorithm' for c in delivered)


def test_multiline_evidence_quotes_keep_related_conditions_in_a_few_exact_selections():
    from backend.app.agent.schemas import EvidenceSpan, EvidenceQuote
    from backend.app.retrieval.context import quote_candidates
    from backend.app.agent.verification import validate_quote
    import hashlib
    text='\n'.join(['A controlled experiment uses the same model and data']*10+[
        'with the deeper model at 7.93 percent test error',
        'and comparable training error; the paper attributes test error to overfitting.'])
    span=EvidenceSpan(span_id='s',parent_passage_id='p',paper_id='paper',owner_id='owner',source_version='v1',
        offset_start=0,offset_end=len(text),text=text,text_hash=hashlib.sha256(text.encode()).hexdigest(),locator={})
    candidates=quote_candidates(span)
    assert len(candidates)<=3
    from backend.app.agent.schemas import EvidenceView
    view=EvidenceView(spans=[span],context_hash='0'*64,token_estimate=0)
    for candidate in candidates:
        quote=EvidenceQuote(passage_id='p',span_id='s',quote_id=candidate['quote_id'])
        assert validate_quote(quote,view)==span
        assert text[quote.start:quote.end]==quote.quote
    assert any('7.93' in c['quote'] and 'overfitting' in c['quote'] for c in candidates)


def test_complete_verified_source_admission_includes_a_missed_passage_and_respects_bounds():
    from backend.app.retrieval.context import complete_source_view, pack_evidence
    from backend.app.core.schemas import ParagraphInput, EvidenceItem
    from backend.app.retrieval.chunking import chunk_paper
    paragraphs=[ParagraphInput(id=f'p{i}',section_id=f's{i}',section_path=f'Section {i}',order=i,
        text='The controlled model uses fixed training inputs.' if i<9 else 'The held-out counterexample has 7.93 percent test error.') for i in range(10)]
    chunks=chunk_paper(paragraphs,paper_id='paper');first=chunks[0]
    item=EvidenceItem(passage_id=first.parent_passage_id,parent_passage_id=first.parent_passage_id,paper_id='paper',rank=1,score=1,
        text=first.text,section_heading='Introduction',section_path=first.section_path,locator=first.locator,contributing_chunks=[first.passage_id])
    cfg=research_settings(get_settings(),'standard',deep_research=True).answering
    targeted=pack_evidence([item],chunks=chunks,paper_id='paper',owner_id='owner',source_version='v1',config=cfg)
    assert not any(s.parent_passage_id=='p9' for s in targeted.spans)
    complete=complete_source_view(chunks,targeted,paper_id='paper',owner_id='owner',source_version='v1',config=cfg)
    assert complete and not complete.truncated and 'p9' in complete.parent_ids
    assert all(s.owner_id=='owner' and s.source_version=='v1' for s in complete.spans)
    assert complete_source_view(chunks,targeted,paper_id='paper',owner_id='owner',source_version='v1',
        config=cfg.model_copy(update={'max_context_bytes':128})) is None
    with pytest.raises(ValueError):
        complete_source_view(chunks,targeted,paper_id='foreign',owner_id='owner',source_version='v1',config=cfg)


@pytest.mark.asyncio
@pytest.mark.parametrize('streaming',[False,True])
async def test_gateway_524_timeout_is_transient_and_retried_once(monkeypatch,streaming):
    import json
    from backend.app.agent.model_router import generate_reliably
    settings=research_settings(get_settings(),'standard',deep_research=True);settings.mock_providers=False
    real_client=httpx.AsyncClient;calls=[]
    def handler(request):
        calls.append(request)
        if len(calls)==1:return httpx.Response(524)
        content='{"answer_draft":{"claims":[],"disposition":"abstained"}}'
        usage={'prompt_tokens':10,'completion_tokens':20}
        if streaming:
            return httpx.Response(200,text='data: '+json.dumps({'choices':[{'delta':{'content':content},'finish_reason':'stop'}],'usage':usage})+'\n\ndata: [DONE]\n\n')
        return httpx.Response(200,json={'choices':[{'message':{'content':content},'finish_reason':'stop'}],'usage':usage})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    router=ModelRouter(settings=settings)
    with settings_context(settings):
        await generate_reliably(router,LLMClient(),[{'role':'user','content':'Read the source.'}],None,time.monotonic()+1200,
            stage='draft0',output_token_cap=3600,on_chunk=(lambda *_:None) if streaming else None)
    assert len(calls)==len(router.attempts)==2
    assert router.attempts[0].error_type=='provider_timeout' and router.attempts[0].usage_estimated
    assert router.attempts[1].success and not router.attempts[1].usage_estimated
