"""Behavioral acceptance at the shared answering and exposed-evidence interfaces."""
import pytest
from pydantic import ValidationError
from backend.app.core.config import Settings
from backend.app.agent.schemas import DraftAnswer


def test_one_chat_model_profile_and_strict_draft_contract():
    settings = Settings()
    assert settings.models.generator == 'chat-model'
    with pytest.raises(ValidationError):
        Settings(answering={'max_recovery_rounds': 2})
    with pytest.raises(ValidationError):
        DraftAnswer(claims=[{'claim_id':'c1','text':'A','evidence_ids':[]},
                            {'claim_id':'c1','text':'B','evidence_ids':[]}])


@pytest.mark.parametrize('basis',[[],['unknown'],['idea']])
def test_proposals_require_existing_factual_premises(basis):
    with pytest.raises(ValidationError):
        DraftAnswer(claims=[dict(claim_id='idea',text='A hypothesis',kind='proposal',basis_claim_ids=basis)])


def test_proposal_release_checks_supported_basis_and_marks_uncertainty():
    from backend.app.agent.schemas import EvidenceView, VerificationReport
    from backend.app.agent.verification import release_supported
    draft = DraftAnswer(claims=[dict(claim_id='fact',text='The source limitation.'),
        dict(claim_id='idea',kind='proposal',basis_claim_ids=['fact'],text='We could test a change.')])
    quote = dict(passage_id='p',span_id='s',quote='source')
    report = VerificationReport(draft_hash='0'*64,context_hash='0'*64,
        claims=[dict(claim_id=c.claim_id,verdict='supported',aspect_ids=['a'],quotes=[quote]) for c in draft.claims],
        aspects=[dict(aspect_id='a',text='Develop an idea',evidence_sufficiency='sufficient',answer_coverage='complete',
                      claim_ids=['fact','idea'],quotes=[quote])])
    view = EvidenceView(context_hash='0'*64,token_estimate=0)
    denied = release_supported(draft,report,view)
    assert denied[0].value=='partial' and len(denied[1])==1
    allowed = release_supported(draft,report,view,allow_proposals=True,language='vi')
    assert allowed[0].value=='completed' and len(allowed[1])==2
    assert allowed[1][1].text.startswith('**Đề xuất nghiên cứu (chưa kiểm chứng):**')
    assert allowed[1][1].evidence_ids == ['p']
    assert allowed[1][1].kind == 'proposal'
    report.claims[0].aspect_ids=[]
    report.aspects[0].claim_ids=['idea']
    assert len(release_supported(draft,report,view,allow_proposals=True)[1])==2
    report.claims[0].verdict='not_enough_evidence'
    assert not release_supported(draft,report,view,allow_proposals=True)[1]
    report.claims[0].verdict='supported'
    report.claims[1].quotes[0].passage_id='unrelated'
    proposal = release_supported(draft,report,view,allow_proposals=True)[1][1]
    assert proposal.evidence_ids == ['unrelated', 'p']


def test_audit_downgrades_supported_claim_without_quote():
    from backend.app.agent.schemas import EvidenceView, VerificationReport
    from backend.app.agent.verification import draft_hash, validate_report
    draft = DraftAnswer(claims=[dict(claim_id='c', text='A claim')])
    view = EvidenceView(context_hash='0'*64, token_estimate=0)
    report = VerificationReport(draft_hash=draft_hash(draft), context_hash=view.context_hash,
        claims=[dict(claim_id='c', verdict='supported', aspect_ids=['a'], quotes=[])],
        aspects=[dict(aspect_id='a', text='Question', evidence_sufficiency='sufficient',
                      answer_coverage='complete', claim_ids=['c'], quotes=[])])
    checked = validate_report(report, draft, view)
    assert checked.claims[0].verdict == 'not_enough_evidence'
    assert checked.aspects[0].evidence_sufficiency == 'insufficient'
    assert checked.aspects[0].answer_coverage == 'partial'


@pytest.mark.parametrize('prefix',[
    '**[UNTESTED PROPOSAL]** ',
    '**Research proposal (untested):** **[UNTESTED PROPOSAL]** ',
    '**Đề xuất nghiên cứu (chưa kiểm chứng):** ',
    '**Proposition de recherche (non testée) :** ',
])
def test_proposal_label_is_emitted_once_without_changing_its_hypothesis(prefix):
    from backend.app.agent.verification import labelled_proposal,PROPOSAL_LABELS
    body = 'We could test a controlled ablation with a predeclared failure threshold.'
    assert labelled_proposal(prefix+body,'en') == PROPOSAL_LABELS['en']+body


def test_quote_id_binding_preserves_exact_api_tex_and_rejects_other_sources():
    import hashlib
    import json
    from backend.app.agent.schemas import EvidenceSpan,EvidenceView,EvidenceQuote
    from backend.app.retrieval.context import quote_candidates
    from backend.app.agent.verification import validate_quote,validate_report,draft_hash,release_supported
    from backend.app.providers.client import parse_stage_content
    from backend.app.agent.prompts import AUDIT_PROMPT,build_stage_messages
    text = r'The API reports \\textbf{1.7$\\times$} speedup. Another sentence gives its conditions.'
    span = EvidenceSpan(span_id='span-api',paper_id='external-paper',owner_id='owner',source_version='snapshot',
        parent_passage_id='external-abstract',offset_start=0,offset_end=len(text),text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),locator={},source_type='external')
    view = EvidenceView(spans=[span],context_hash='0'*64,parent_ids=['external-abstract'],token_estimate=0)
    candidate = quote_candidates(span)[0]
    args = dict(passage_id=span.parent_passage_id,span_id=span.span_id,quote_id=candidate['quote_id'])
    selection = EvidenceQuote(**args)
    assert selection.quote == ''
    assert validate_quote(selection,view) == span
    assert selection.quote == text[:text.index(' Another')]
    assert span.text[selection.start:selection.end] == selection.quote
    assert r'\\times' in selection.quote
    for patch in ({'quote_id':'quote_unknown'},{'span_id':'other-span'}, {'passage_id':'other-passage'},
                  {'start':1},{'quote':'A different assertion.'}):
        with pytest.raises(ValueError):
            validate_quote(EvidenceQuote(**(args|patch)),view)
    other_owner = view.model_copy(update={'spans':[span.model_copy(update={'owner_id':'other-owner'})]})
    with pytest.raises(ValueError):
        validate_quote(EvidenceQuote(**args),other_owner)
    # Keep legacy matching strict: normalized TeX is not an exact quotation.
    with pytest.raises(ValueError):
        validate_quote(EvidenceQuote(passage_id=span.parent_passage_id,span_id=span.span_id,
            quote=candidate['quote'].replace(r'\\times',r'\times')),view)
    draft = DraftAnswer(claims=[dict(claim_id='c1',text=candidate['quote'],evidence_ids=[span.parent_passage_id])])
    audit_payload = dict(question='What does the API abstract report?',view=view.model_dump(mode='json'),
        draft=draft.model_dump(mode='json'))
    messages = build_stage_messages(AUDIT_PROMPT,audit_payload)
    assert '['+candidate['quote_id']+'] '+candidate['quote'] in messages[-1]['content']
    assert messages[-1]['content'].count(candidate['quote']) == 1  # Source body appears once; draft is JSON-escaped.
    raw = dict(claims=[dict(claim_id='c1',verdict='supported',quotes=[args])],
        aspects=[dict(aspect_id='a1',text='The reported result',evidence_sufficiency='sufficient',
            answer_coverage='complete',claim_ids=['c1'],quotes=[args])])
    typed = parse_stage_content(json.dumps({'verification_report':raw}),'audit0',
        bindings={'draft_hash':draft_hash(draft),'context_hash':view.context_hash})['verification_report']
    checked = validate_report(typed,draft,view)
    assert checked.claims[0].quotes[0].quote == candidate['quote']
    assert release_supported(draft,checked,view)[0].value == 'completed'


def test_quote_candidate_segments_are_bounded_and_tied_to_source_text_hash():
    import hashlib
    from backend.app.retrieval.context import quote_candidates
    text = 'One long sentence '+'word '*1000+'. A final sentence.'
    source = dict(span_id='s',paper_id='p',owner_id='owner',source_version='v1',text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest())
    candidates = quote_candidates(source)
    assert all(0 < len(item['quote']) <= 2000 for item in candidates)
    assert all(text[item['start']:item['end']] == item['quote'] for item in candidates)
    assert ''.join(''.join(item['quote'].split()) for item in candidates) == ''.join(text.split())
    assert len({item['quote_id'] for item in candidates}) == len(candidates)
    with pytest.raises(ValueError):
        quote_candidates(source|{'text':'A changed source.'})


def test_line_heavy_sources_keep_quote_selection_overhead_bounded():
    import hashlib
    from backend.app.retrieval.context import quote_candidates
    text = 'Metric row.\n'*1000
    source = dict(span_id='table',paper_id='paper',owner_id='owner',source_version='v1',
        text=text,text_hash=hashlib.sha256(text.encode()).hexdigest())
    candidates = quote_candidates(source)
    assert len(candidates) < 30
    assert sum(len(c['quote_id'])+4 for c in candidates) < 600
    assert all(text[c['start']:c['end']] == c['quote'] for c in candidates)


def test_math_context_keeps_adjacent_display_and_definitions_in_the_same_section():
    from backend.app.core.schemas import PassageChunk,SourceLocation
    from backend.app.core.config import AnsweringConfig
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    texts=['Scaled attention divides by $\\sqrt{d_k}$.',
           '$A(Q,K,V)=\\operatorname{softmax}(QK^T/\\sqrt{d_k})V$',
           '$Q$, $K$, and $V$ are the query, key and value matrices.',
           'An unrelated equation $x=2$ from another section.']
    chunks=[PassageChunk(passage_id=f'p{i}',parent_passage_id=f'p{i}',paper_id='paper',section_id='s' if i<3 else 'other',
        section_path='Attention',paragraph_order=i,text=text,offset_start=0,offset_end=len(text),locator=SourceLocation())
        for i,text in enumerate(texts)]
    items=group_chunks_by_parent([(chunks[0],1)])
    args=dict(chunks=chunks,paper_id='paper',owner_id='owner',source_version='v1',config=AnsweringConfig())
    assert pack_evidence(items,**args).parent_ids==['p0']
    expanded=pack_evidence(items,**args,with_equation_context=True)
    assert expanded.parent_ids==['p0','p1','p2'] and expanded.spans[1].text==texts[1]


def test_exposed_span_trimming_and_complementary_same_parent():
    from backend.app.agent.schemas import EvidenceQuote
    from backend.app.retrieval.context import pack_evidence
    from backend.app.agent.verification import validate_quote
    from backend.app.core.schemas import PassageChunk, EvidenceItem, SourceLocation
    from backend.app.core.config import AnsweringConfig
    chunks = [PassageChunk(passage_id='p:c0', parent_passage_id='p',paper_id='paper',section_id='s',section_path='Results',
                          paragraph_order=0,text='Dataset is Alpha.',locator=SourceLocation(),offset_start=0,offset_end=17),
              PassageChunk(passage_id='p:c1',parent_passage_id='p',paper_id='paper',section_id='s',section_path='Results',
                          paragraph_order=0,text='Test F1 is 78.4.',locator=SourceLocation(),offset_start=18,offset_end=34)]
    def item(c):
        return EvidenceItem(passage_id='p',parent_passage_id='p',paper_id='paper',rank=1,score=1,section_heading='Results',
                            section_path='Results',text=c.text,locator=c.locator,contributing_chunks=[c.passage_id])
    args = dict(chunks=chunks,paper_id='paper',owner_id='owner',source_version='v1',config=AnsweringConfig())
    first = pack_evidence([item(chunks[0])],**args)
    merged = pack_evidence([item(chunks[1])], previous=first,**args)
    assert len(merged.spans) == 2 and merged.parent_ids == ['p']
    assert pack_evidence([item(chunks[0])], previous=first,**args).context_hash == first.context_hash
    span = first.spans[0]
    with pytest.raises(ValueError):
        validate_quote(EvidenceQuote(passage_id='p',span_id=span.span_id,quote='Test F1 is 78.4.',start=0,end=16), first)
    with pytest.raises(ValueError):
        pack_evidence([item(chunks[0]).model_copy(update={'paper_id':'other'})],**args)


@pytest.mark.asyncio
async def test_shared_answering_early_stop_and_b2_prunes_valid_id_wrong_number():
    from backend.app.agent.self_healing import run_answering
    from backend.app.providers.client import LLMClient as LLMGateway
    from backend.app.agent.model_router import ModelRouter
    from backend.app.core.schemas import PassageChunk, SourceLocation, EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunk = PassageChunk(passage_id='p',parent_passage_id='p',paper_id='paper',section_id='s',section_path='Results',
                         paragraph_order=0,text='Test F1 is 78.4.',locator=SourceLocation(),offset_start=0,offset_end=16)
    async def retrieve(**kw):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',
                              evidence=group_chunks_by_parent([(chunk,1)]))
    router = ModelRouter()
    result = await run_answering('r','paper','owner','What is the test F1?',chunks=[chunk],source_version='v1',
                                retrieve=retrieve,router=router,gateway=LLMGateway())
    assert result.answer_blocks[0].text == 'Test F1 is 78.4.'
    assert result.answering_metadata.stop_reason == 'sufficient'
    assert result.answering_metadata.recovery_rounds == 0
    assert [a.stage for a in router.attempts] == ['draft0','audit0']
    assert result.answering_metadata.answer_outcome == 'answered'


from backend.app.agent.schemas import DraftAnswer, VerificationReport, EvidenceQuote


class ScenarioGateway:
    """Independent, known source answers for numeric and missing-aspect cases."""
    def __init__(self, scenario='repair', fail_stage=None):
        self.scenario, self.fail_stage, self.calls = scenario, fail_stage, []

    async def generate_step(self, *, messages, **kw):
        import json
        data = self.stage_payload
        stage = self.expected_stage
        self.calls.append(stage)
        if stage == self.fail_stage:
            raise TimeoutError('fixture timeout')
        if stage == 'draft0':
            draft = DraftAnswer(claims=[dict(claim_id='c1',text='Dataset is Alpha.',evidence_ids=['data']),
                                       dict(claim_id='c2',text='Test F1 is 99.9.',evidence_ids=['data'])])
            return dict(answer_draft=draft,usage=dict(input_tokens=100,output_tokens=80))
        if stage == 'correction1':
            claims=[dict(claim_id='c1',text='Dataset is Alpha.',evidence_ids=['data'])]
            if self.scenario!='still_wrong':
                claims.append(dict(claim_id='c2',text='Test F1 is 78.4.',evidence_ids=['metric']))
            else:
                claims.append(dict(claim_id='c2',text='Test F1 is 99.9.',evidence_ids=['metric']))
            return dict(answer_draft=DraftAnswer(claims=claims),usage=dict(input_tokens=100,output_tokens=80))
        spans=data['view']['spans']
        def quote(text):
            span=next((s for s in spans if text in s['text']),None)
            return [] if span is None else [dict(passage_id=span['parent_passage_id'],span_id=span['span_id'],
                 quote=text,start=span['text'].index(text),end=span['text'].index(text)+len(text))]
        aq=quote('Dataset is Alpha.')
        mq=quote('Test F1 is 78.4.')
        claims=[]
        for c in data['draft']['claims']:
            q=quote(c['text'])
            claims.append(dict(claim_id=c['claim_id'],verdict='supported' if q else 'contradicted' if mq else 'not_enough_evidence',
                aspect_ids=['a1' if c['claim_id']=='c1' else 'a2'],quotes=q or mq))
        report = VerificationReport(draft_hash=data['draft_hash'],context_hash=data['view']['context_hash'],claims=claims,
            aspects=[dict(aspect_id='a1',text='Dataset',evidence_sufficiency='sufficient' if aq else 'insufficient',
                          answer_coverage='complete' if any(c['claim_id']=='c1' for c in claims) else 'missing',
                          claim_ids=['c1'] if any(c['claim_id']=='c1' for c in claims) else [],quotes=aq),
                     dict(aspect_id='a2',text='Test F1',evidence_sufficiency='sufficient' if mq else 'insufficient',
                          answer_coverage='complete' if any(c['claim_id']=='c2' and c['verdict']=='supported' for c in claims) else 'missing',
                          claim_ids=['c2'] if any(c['claim_id']=='c2' for c in claims) else [],quotes=mq)],
            recovery_queries=[dict(query_id='q1',query='test F1 results',target_aspect_ids=['a2'])] if stage=='audit0' and not mq else [])
        if self.scenario=='invalid_query' and report.recovery_queries:
            report.recovery_queries[0].query='confirm F1 99.9'
        if self.scenario=='bad_hash': report.context_hash='0'*64
        if self.scenario=='missing_claim': report.claims=report.claims[:1]
        if self.scenario=='fake_quote' and report.claims[0].quotes:
            report.claims[0].quotes[0].quote='invented text'
        return dict(verification_report=report,usage=dict(input_tokens=200,output_tokens=100))


def numeric_fixture():
    from backend.app.core.schemas import PassageChunk, SourceLocation
    def chunk(id,text):
        return PassageChunk(passage_id=id,parent_passage_id=id,paper_id='paper',section_id='s',section_path='Results',
            paragraph_order=0,text=text,locator=SourceLocation(element_id=id),offset_start=0,offset_end=len(text))
    return [chunk('data','Dataset is Alpha.'),chunk('metric','Test F1 is 78.4.')]


@pytest.mark.asyncio
@pytest.mark.parametrize('method,initial,scenario,reason,outcome,calls,rounds',[
    ('B1',1,'repair','sufficient','answered',1,0),
    ('B2',1,'repair','verification_only','partial',2,0),
    ('P1',2,'repair','corrected','answered',4,1),
    ('P1',1,'repair','corrected','answered',4,1),
    ('P1',1,'no_new','no_new_evidence','partial',2,1),
    ('P1',1,'invalid_query','no_valid_recovery_query','partial',2,0),
    ('P1',2,'still_wrong','recovery_limit','partial',4,1),
    ('P1',1,'bad_hash','verification_error',None,2,0),
    ('P1',1,'missing_claim','verification_error',None,2,0),
    ('P1',1,'fake_quote','verification_error',None,2,0),
])
async def test_numeric_recovery_and_fail_closed(method,initial,scenario,reason,outcome,calls,rounds):
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks=numeric_fixture(); searches=[]; gateway=ScenarioGateway(scenario)
    async def retrieve(**kw):
        searches.append(kw['query'])
        available=chunks[:initial] if len(searches)==1 or scenario=='no_new' else chunks
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',
            evidence=group_chunks_by_parent([(c,1) for c in available]))
    result=await run_answering('r','paper','owner','Which dataset and test F1?',method_id=method,
        chunks=chunks,source_version='v1',retrieve=retrieve,gateway=gateway)
    assert result.answering_metadata.stop_reason==reason
    assert result.answering_metadata.answer_outcome==outcome
    assert len(gateway.calls)==calls
    assert result.answering_metadata.recovery_rounds==rounds
    assert len(searches)==(2 if scenario in {'repair','no_new'} and method=='P1' and initial==1 else 1)
    if method!='B1': assert all('99.9' not in b.text for b in result.answer_blocks)
    if reason=='corrected': assert '78.4' in result.answer_blocks[-1].text


@pytest.mark.asyncio
@pytest.mark.parametrize('failed_stage',['correction1','audit1'])
async def test_failed_repair_retains_only_audited_initial_snapshot(failed_stage):
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks=numeric_fixture()
    async def retrieve(**kw):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',
            evidence=group_chunks_by_parent([(c,1) for c in chunks]))
    result=await run_answering('r','paper','owner','Which dataset and test F1?',chunks=chunks,
        source_version='v1',retrieve=retrieve,gateway=ScenarioGateway(fail_stage=failed_stage))
    assert result.status.value=='partial'
    assert result.answering_metadata.verification_state=='initial_only'
    assert [b.text for b in result.answer_blocks]==['Dataset is Alpha.']


@pytest.mark.asyncio
async def test_typed_http_parser_records_failed_parse_usage_and_never_falls_back(monkeypatch):
    import httpx, time
    from backend.app.agent.model_router import ModelRouter,generate_bounded
    from backend.app.providers.client import LLMClient as LLMGateway
    from backend.app.core.config import get_settings
    monkeypatch.setattr(get_settings(),'mock_providers',False)
    real=httpx.AsyncClient; requests=[]
    def respond(request):
        requests.append(request)
        return httpx.Response(200,json={'model':'returned-chat_model','choices':[{'message':{'content':'{"answer_draft":'},'finish_reason':'length'}],
                                       'usage':{'prompt_tokens':37,'completion_tokens':19}})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:real(transport=httpx.MockTransport(respond),**kw))
    router=ModelRouter()
    with pytest.raises(RuntimeError):
        await generate_bounded(router,LLMGateway(api_key='fixture'),[{'role':'user','content':'x'}],None,time.monotonic()+30,stage='draft0')
    assert len(requests)==1
    attempt=router.attempts[0]
    assert (attempt.input_tokens,attempt.output_tokens)==(37,19)
    assert attempt.stage=='draft0' and attempt.finish_reason=='length'
    assert attempt.returned_model=='returned-chat_model' and not attempt.usage_estimated
    assert router.get_active_model()=='chat-model'


@pytest.mark.asyncio
async def test_product_metadata_is_identical_in_poll_sse_and_history():
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.agent.runs import create_or_get_run,_active_run_tasks,get_run
    from backend.app.routes.agent import get_run_events
    from backend.app.user_state import conversation_detail
    import json
    paras=[ParagraphInput(id='p',section_id='s',section_path='Results',text='Test F1 is 78.4.')]
    req=PaperIngestRequest(title='Fixture',arxiv_id='test',canonical_url='https://arxiv.org/html/test',paragraphs=paras)
    store_paper_and_chunks('fixture','owner',req,'hash',chunk_paper(paras,paper_id='fixture'),True,True)
    request=AgentRunRequest(request_id='same',paper_id='fixture',question='What is the test F1?',mode='A1',level='high')
    start,_,_=await create_or_get_run(request,'owner')
    await _active_run_tasks['owner',start.run_id]
    result=get_run(start.run_id,'owner')
    assert result.answering_metadata.method_id=='P1' and result.answering_metadata.verification_state=='verified'
    assert result.answer_blocks and result.serving_model is None
    from backend.app.core.db import get_connection
    assert get_connection().execute("SELECT serving_model FROM runs WHERE run_id=?", (start.run_id,)).fetchone()[0] == 'chat-model'
    detail=conversation_detail('owner',result.chat_id)
    assert detail['messages'][-1]['answeringMetadata']==result.answering_metadata.model_dump()
    response=await get_run_events(start.run_id,'owner')
    events=[part async for part in response.body_iterator]
    done=json.loads(events[-1].removeprefix('data: '))
    assert done['answering_metadata']==result.answering_metadata.model_dump()
    assert done['answer_blocks']==[b.model_dump() for b in result.answer_blocks]
    duplicate,new,conflict=await create_or_get_run(request,'owner')
    assert not new and not conflict and duplicate.run_id==start.run_id
    assert get_run(start.run_id,'other') is None


@pytest.mark.asyncio
async def test_empty_initial_retrieval_can_recover_without_unsupported_draft():
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks=numeric_fixture();searches=[];gateway=ScenarioGateway()
    async def retrieve(**kw):
        searches.append(kw['query'])
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',
            evidence=group_chunks_by_parent([(c,1) for c in chunks]) if len(searches)>1 else [])
    result=await run_answering('r','paper','owner','Which dataset and test F1?',chunks=chunks,source_version='v1',
        retrieve=retrieve,gateway=gateway)
    assert result.answering_metadata.answer_outcome=='answered'
    assert gateway.calls==['audit0','correction1','audit1']
    assert len(searches)==2 and result.answering_metadata.retrieval_rounds==2


@pytest.mark.asyncio
async def test_budget_reserves_first_audit_and_preserves_initial_checked_answer():
    from backend.app.agent.self_healing import run_answering
    from backend.app.agent.model_router import ModelRouter
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.core.config import get_settings
    chunks=numeric_fixture();gateway=ScenarioGateway()
    async def retrieve(**kw):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',evidence=group_chunks_by_parent([(chunks[0],1)]))
    tiny=ModelRouter(token_budget=1000)
    first=await run_answering('r','paper','owner','Which dataset and test F1?',chunks=chunks,source_version='v1',
        retrieve=retrieve,gateway=gateway,router=tiny)
    assert first.status.value=='failed' and first.answering_metadata.stop_reason=='budget_limited'
    assert gateway.calls==[] and tiny.attempts==[]
    settings=get_settings().model_copy(deep=True)
    settings.answering.minimum_correction_seconds=120
    second=await run_answering('r2','paper','owner','Which dataset and test F1?',chunks=chunks,source_version='v1',
        retrieve=retrieve,gateway=gateway,settings=settings)
    assert second.answering_metadata.stop_reason=='budget_limited'
    assert second.answering_metadata.recovery_rounds==0
    assert [b.text for b in second.answer_blocks]==['Dataset is Alpha.']


@pytest.mark.asyncio
@pytest.mark.parametrize('cancel_stage',['draft0','audit0','correction1','audit1','retrieval'])
async def test_cancel_at_every_stage_is_terminal_and_accounts_attempts(cancel_stage):
    import asyncio
    from backend.app.agent.self_healing import run_answering
    from backend.app.agent.model_router import ModelRouter
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks=numeric_fixture();entered=asyncio.Event();router=ModelRouter();search_count=0
    class Gateway(ScenarioGateway):
        async def generate_step(self,**kw):
            if self.expected_stage==cancel_stage:
                entered.set();await asyncio.Event().wait()
            return await super().generate_step(**kw)
    async def retrieve(**kw):
        nonlocal search_count
        search_count+=1
        if cancel_stage=='retrieval' and search_count==2:
            entered.set();await asyncio.Event().wait()
        available=chunks[:1] if cancel_stage=='retrieval' else chunks
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',
            evidence=group_chunks_by_parent([(c,1) for c in available]))
    task=asyncio.create_task(run_answering('r','paper','owner','Which dataset and test F1?',chunks=chunks,
        source_version='v1',retrieve=retrieve,gateway=Gateway(),router=router))
    await asyncio.wait_for(entered.wait(),2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError): await task
    if cancel_stage!='retrieval':
        attempt=router.attempts[-1]
        assert attempt.error_type=='cancelled' and attempt.stage==cancel_stage
        assert attempt.input_tokens>0 and attempt.output_tokens>0 and attempt.usage_estimated
    assert router.answering_summary.recovery_rounds<=1


def test_b0_full_text_is_never_silently_truncated():
    from backend.app.retrieval.context import full_paper_view
    from backend.app.core.schemas import ParagraphInput
    paragraphs=[ParagraphInput(id='p',section_id='s',section_path='Results',text='ALL canonical text '*1000)]
    with pytest.raises(ValueError,match='context_ineligible'):
        full_paper_view(paragraphs,paper_id='p',owner_id='o',source_version='v1',context_limit=2000)
    with pytest.raises(ValueError,match='context_ineligible'):
        full_paper_view([],paper_id='p',owner_id='o',source_version='v1',context_limit=30000)


@pytest.mark.asyncio
async def test_additive_migration_preserves_existing_runs_and_null_metadata():
    from backend.app.core.db import get_connection,init_db
    from backend.app.agent.runs import row_to_run_response
    conn=get_connection()
    for col in ('answering_metadata','verification_trace'):
        conn.execute('ALTER TABLE runs DROP COLUMN '+col)
    conn.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,tokens_used,answer_blocks) VALUES ('old','o','p','oldreq','oldfinger','completed','2026-01-01','2026-01-01','2026-01-01',731,'[{\"text\":\"Historical\",\"evidence_ids\":[]}]')")
    conn.commit();init_db();init_db()
    row=conn.execute("SELECT * FROM runs WHERE run_id='old'").fetchone()
    assert row['tokens_used']==731 and row['request_fingerprint']=='oldfinger'
    response=row_to_run_response(row)
    assert response.answering_metadata is None and response.answer_blocks[0].text=='Historical'


@pytest.mark.asyncio
async def test_missing_success_usage_is_reserved_instead_of_zero():
    import time
    from backend.app.agent.model_router import ModelRouter,generate_bounded
    class Gateway:
        async def generate_step(self,**kw): return {'usage':None}
    router=ModelRouter()
    await generate_bounded(router,Gateway(),[{'role':'user','content':'hello'}],None,time.monotonic()+10,stage='draft0')
    assert router.usage_estimated and router.attempts[0].usage_estimated
    assert router.attempts[0].input_tokens>0 and router.attempts[0].output_tokens>0


@pytest.mark.parametrize('payload',[
    '{"answer_draft":{"claims":[]}',
    '{"answer_draft":{"claims":[{"claim_id":"c","text":"x","evidence_ids":[],"invented":true}]}}',
    '{"verification_report":{"claims":[],"aspects":[],"draft_hash":"bad","context_hash":"bad"}}',
])
def test_typed_stage_parser_does_not_repair_missing_semantic_records(payload):
    from backend.app.providers.client import parse_stage_content
    with pytest.raises(RuntimeError):
        parse_stage_content(payload,'audit0' if 'verification_report' in payload else 'draft0')


def test_typed_stage_parser_preserves_tex_and_rejects_unknown_verdict():
    import json
    from backend.app.providers.client import parse_stage_content
    text=r'The expression is $\frac{1}{2}$.'
    value=parse_stage_content(json.dumps({'answer_draft':{'claims':[{'claim_id':'c','text':text,'evidence_ids':['p']}]}}),'draft0')
    assert value['answer_draft'].claims[0].text==text
    with pytest.raises(ValidationError):
        VerificationReport(draft_hash='a'*64,context_hash='b'*64,aspects=[],claims=[{'claim_id':'c','verdict':'probably_true'}])


@pytest.mark.asyncio
@pytest.mark.parametrize('method',['B1','B2','P1'])
async def test_effective_top_k_and_parent_caps_reach_runtime(method):
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.config import get_settings
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.providers.client import LLMClient as LLMGateway
    cfg=get_settings().model_copy(deep=True);cfg.answering.initial_top_k=1;cfg.answering.max_unique_parent_evidence=1
    seen=[];chunks=numeric_fixture()
    async def retrieve(**kw):
        seen.append(kw)
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',evidence=group_chunks_by_parent([(c,1) for c in chunks]))
    result=await run_answering('r','paper','owner','Which dataset?',method_id=method,settings=cfg,chunks=chunks,
        source_version='v1',retrieve=retrieve,gateway=LLMGateway())
    assert seen[0]['top_k']==1
    assert len(result.evidence)==1
    assert result.verification_trace.stages[0]['input']['view']['parent_ids']==['data']


@pytest.mark.asyncio
async def test_missing_question_aspect_is_independent_of_supported_emitted_claims():
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    class Gateway(ScenarioGateway):
        async def generate_step(self,**kw):
            result=await super().generate_step(**kw)
            if self.expected_stage=='draft0': result['answer_draft'].claims=result['answer_draft'].claims[:1]
            return result
    chunks=numeric_fixture()
    async def retrieve(**kw):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',evidence=group_chunks_by_parent([(c,1) for c in chunks]))
    result=await run_answering('r','paper','owner','Which dataset and test F1?',method_id='B2',chunks=chunks,
        source_version='v1',retrieve=retrieve,gateway=Gateway())
    assert result.answering_metadata.answer_outcome=='partial'
    assert result.answering_metadata.missing_aspects==['Test F1']
    assert [b.text for b in result.answer_blocks]==['Dataset is Alpha.']


@pytest.mark.asyncio
async def test_context_trimmed_tail_cannot_be_quoted_even_with_valid_parent_and_hash():
    from backend.app.retrieval.context import pack_evidence
    from backend.app.core.config import AnsweringConfig
    from backend.app.core.schemas import PassageChunk,SourceLocation
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.agent.verification import validate_quote
    text='visible beginning '+('long context '*300)+'HIDDEN TAIL'
    chunk=PassageChunk(passage_id='p',parent_passage_id='p',paper_id='paper',section_id='s',section_path='S',paragraph_order=0,
                      text=text,offset_start=0,offset_end=len(text),locator=SourceLocation())
    view=pack_evidence(group_chunks_by_parent([(chunk,1)]),chunks=[chunk],paper_id='paper',owner_id='owner',source_version='v1',config=AnsweringConfig(max_context_bytes=1000))
    assert view.truncated and 'HIDDEN TAIL' not in view.spans[0].text
    with pytest.raises(ValueError):
        validate_quote(EvidenceQuote(passage_id='p',span_id=view.spans[0].span_id,quote='HIDDEN TAIL',start=len(text)-11,end=len(text)),view)


def test_span_offsets_refer_to_canonical_source_even_with_leading_whitespace():
    from backend.app.retrieval.chunking import chunk_paragraph
    from backend.app.core.schemas import ParagraphInput
    paragraph=ParagraphInput(id='p',section_id='s',section_path='S',text='  Dataset is Alpha.\n')
    chunks=chunk_paragraph(paragraph,paper_id='paper')
    assert chunks[0].offset_start==2
    assert paragraph.text[chunks[0].offset_start:chunks[0].offset_end]==chunks[0].text


@pytest.mark.asyncio
@pytest.mark.parametrize('stage',['draft0','audit0'])
async def test_typed_stages_use_existing_http_transport_and_same_chat_model(stage,monkeypatch):
    import json,time,httpx
    from backend.app.agent.model_router import ModelRouter,generate_bounded
    from backend.app.providers.client import LLMClient as LLMGateway
    text=r'The expression is $\frac{1}{2}$.'
    if stage=='draft0':
        payload={'answer_draft':dict(claims=[dict(claim_id='c1',text=text,evidence_ids=['p'])])}
    else:
        payload={'verification_report':dict(draft_hash='a'*64,context_hash='b'*64,aspects=[dict(aspect_id='a1',text='Metric',evidence_sufficiency='insufficient',answer_coverage='missing')],claims=[])}
    real=httpx.AsyncClient;calls=[]
    def response(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200,json=dict(model='chat-model',choices=[dict(message=dict(content=json.dumps(payload)),finish_reason='stop')],usage=dict(prompt_tokens=80,completion_tokens=30)))
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:real(transport=httpx.MockTransport(response),**kw))
    router=ModelRouter()
    cap=2048 if stage=='draft0' else 3072
    result=await generate_bounded(router,LLMGateway(api_key='fixture',mock=False),[dict(role='user',content='Fixture')],None,time.monotonic()+30,stage=stage,output_token_cap=cap)
    assert calls[0]['model']=='chat-model' and calls[0]['max_tokens']==cap
    assert calls[0]['temperature']==0 and calls[0]['stream'] is False
    assert router.attempts[0].stage==stage and router.attempts[0].input_tokens==80
    if stage=='draft0': assert result['answer_draft'].claims[0].text==text


def test_audit_links_are_generated_once_without_inventing_verdicts_or_quotes():
    import json
    from backend.app.providers.client import parse_stage_content
    from backend.app.agent.verification import draft_hash,validate_report
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.core.config import AnsweringConfig
    chunks=numeric_fixture()
    view=pack_evidence(group_chunks_by_parent([(chunks[0],1)]),chunks=chunks,paper_id='paper',
        owner_id='owner',source_version='v1',config=AnsweringConfig())
    draft=DraftAnswer(claims=[dict(claim_id='c1',text=chunks[0].text)])
    quote=dict(passage_id=chunks[0].parent_passage_id,span_id=view.spans[0].span_id,quote=chunks[0].text)
    report=dict(claims=[dict(claim_id='c1',verdict='supported',quotes=[quote])],
        aspects=[dict(aspect_id='a1',text='Dataset',evidence_sufficiency='sufficient',answer_coverage='complete',
                      claim_ids=['c1'],quotes=[quote])])
    bindings=dict(draft_hash=draft_hash(draft),context_hash=view.context_hash)
    parsed=parse_stage_content(json.dumps(dict(verification_report=report)),'audit0',bindings)['verification_report']
    assert validate_report(parsed,draft,view).claims[0].aspect_ids==['a1']
    # A source-supported background claim cannot add its own association to an
    # aspect that only references another claim, then slip through release.
    draft.claims.append(draft.claims[0].model_copy(update={'claim_id':'c2'}))
    report['claims'].append(dict(claim_id='c2',verdict='supported',aspect_ids=['a1'],quotes=[quote]))
    report['claims'][0]['aspect_ids']=['a1']
    report['aspects'][0]['claim_ids']=['c2']
    bindings['draft_hash']=draft_hash(draft)
    contradictory=parse_stage_content(json.dumps(dict(verification_report=report)),'audit0',bindings)['verification_report']
    with pytest.raises(ValueError,match='Inconsistent aspect/claim association'):
        validate_report(contradictory,draft,view)
    report['claims'][0].pop('verdict')
    with pytest.raises(RuntimeError):
        parse_stage_content(json.dumps(dict(verification_report=report)),'audit0',bindings)


def test_unknown_pricing_is_not_reported_as_zero_dollars():
    from backend.app.telemetry.usage import record_usage,get_owner_daily_usage
    record_usage('owner','draft0','gateway','chat-model',input_tokens=10,output_tokens=5)
    record_usage('owner','old','gateway','chat-model',input_tokens=10,output_tokens=5,cost_usd=0.0)
    assert get_owner_daily_usage('owner')['cost_usd'] is None


@pytest.mark.parametrize('wrong_claim',[
    'Method X achieves dev F1 78.4.',
    'Baseline achieves test F1 78.4.',
    'Method X improves test F1 by 3.2%.',
    'Method X improves test F1 by 32 percentage points.',
    'The method uses external data.',
])
def test_valid_citation_cannot_release_wrong_numeric_qualifier_or_negation(wrong_claim):
    """Known fixture verdicts test the gate; they do not evaluate chat model accuracy."""
    from backend.app.core.schemas import PassageChunk,SourceLocation
    from backend.app.core.config import AnsweringConfig
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.retrieval.context import pack_evidence
    from backend.app.agent.verification import draft_hash,validate_report,release_supported
    source='Method X achieves test F1 78.4; baseline test F1 is 75.2, an improvement of 3.2 percentage points. The method does not use external data.'
    chunk=PassageChunk(passage_id='p',parent_passage_id='p',paper_id='paper',section_id='s',section_path='Results',paragraph_order=0,text=source,
                      locator=SourceLocation(),offset_start=0,offset_end=len(source))
    view=pack_evidence(group_chunks_by_parent([(chunk,1)]),chunks=[chunk],paper_id='paper',owner_id='owner',source_version='v1',config=AnsweringConfig())
    draft=DraftAnswer(claims=[dict(claim_id='c1',text=wrong_claim,evidence_ids=['p'])])
    quote=dict(passage_id='p',span_id=view.spans[0].span_id,quote=source,start=0,end=len(source))
    report=VerificationReport(draft_hash=draft_hash(draft),context_hash=view.context_hash,
        claims=[dict(claim_id='c1',verdict='contradicted',aspect_ids=['a1'],quotes=[quote])],
        aspects=[dict(aspect_id='a1',text='Metric, split, baseline, units and data use',evidence_sufficiency='sufficient',answer_coverage='missing',claim_ids=['c1'],quotes=[quote])])
    report=validate_report(report,draft,view)
    state,blocks,outcome,*_=release_supported(draft,report,view)
    assert blocks==[] and outcome=='abstained' and state.value=='evidence_only'


@pytest.mark.asyncio
async def test_gateway_outage_explains_failure_without_publishing_a_draft():
    import httpx
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    chunks=numeric_fixture()
    async def retrieve(**kwargs):
        return EvidenceResult(request_id='r',paper_id='paper',status='ok',retrieval_mode='B4',evidence=group_chunks_by_parent([(chunks[0],1)]))
    class Gateway:
        async def generate_step(self,**kwargs): raise httpx.ConnectError('Connection refused')
    result=await run_answering('r','paper','owner','Which dataset?',chunks=chunks,source_version='v1',retrieve=retrieve,gateway=Gateway())
    assert result.status.value=='failed' and result.answer_blocks==[]
    assert 'research service' in result.error_message.lower() and 'unavailable' in result.error_message.lower()


def test_audit_wire_omits_hash_copying_but_backend_binds_exact_source_offsets():
    import json
    from backend.app.providers.client import parse_stage_content
    from backend.app.agent.verification import validate_quote
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.core.config import AnsweringConfig
    chunks=numeric_fixture();view=pack_evidence(group_chunks_by_parent([(chunks[0],1)]),chunks=chunks,paper_id='paper',owner_id='owner',source_version='v1',config=AnsweringConfig())
    quote=dict(passage_id='data',span_id=view.spans[0].span_id,quote='Alpha')
    raw=dict(schema_version='1',aspects=[dict(aspect_id='a1',text='Dataset',evidence_sufficiency='sufficient',answer_coverage='complete',claim_ids=['c1'],quotes=[quote])],
             claims=[dict(claim_id='c1',verdict='supported',aspect_ids=['a1'],quotes=[quote])])
    parsed=parse_stage_content(json.dumps({'verification_report':raw}),'audit0',bindings={'draft_hash':'a'*64,'context_hash':view.context_hash})['verification_report']
    assert parsed.draft_hash=='a'*64
    q=parsed.claims[0].quotes[0];validate_quote(q,view)
    assert (q.start,q.end)==(11,16)
    raw['draft_hash']='b'*64
    with pytest.raises(RuntimeError):
        parse_stage_content(json.dumps({'verification_report':raw}),'audit0',bindings={'draft_hash':'a'*64,'context_hash':view.context_hash})


def test_unbound_quotes_reject_ambiguity_and_conflicting_supplied_offsets():
    from backend.app.agent.verification import validate_quote
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    from backend.app.core.config import AnsweringConfig
    chunks=numeric_fixture();view=pack_evidence(group_chunks_by_parent([(chunks[0],1)]),chunks=chunks,
        paper_id='paper',owner_id='owner',source_version='v1',config=AnsweringConfig())
    quote=dict(passage_id='data',span_id=view.spans[0].span_id,quote='Alpha')
    with pytest.raises(ValueError,match='conflicts'):
        validate_quote(EvidenceQuote(**quote,start=0),view)
    repeated=view.model_copy(deep=True);repeated.spans[0].text='Alpha and Alpha'
    with pytest.raises(ValueError,match='one exact source occurrence'):
        validate_quote(EvidenceQuote(**quote),repeated)


@pytest.mark.asyncio
async def test_recovery_queries_run_concurrently_and_keep_deterministic_evidence():
    import asyncio
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import EvidenceResult
    from backend.app.retrieval.hybrid import group_chunks_by_parent
    class TwoQueryGateway(ScenarioGateway):
        async def generate_step(self, *args, **kwargs):
            result = await super().generate_step(*args, **kwargs)
            if self.expected_stage == 'audit0' and result.get('verification_report'):
                report = result['verification_report']
                if report.recovery_queries:
                    query = report.recovery_queries[0]
                    report.recovery_queries.append(query.model_copy(update={'query_id': 'q2', 'query': 'test F1 metric'}))
            return result
    chunks = numeric_fixture()
    initial = True
    started = set()
    both = asyncio.Event()
    async def retrieve(**kw):
        nonlocal initial
        if initial:
            initial = False
            available = chunks[:1]
        else:
            started.add(kw['query'])
            if len(started) == 2:
                both.set()
            # Sequential execution deadlocks and fails the check.
            await asyncio.wait_for(both.wait(), 2)
            available = chunks
        return EvidenceResult(request_id='r', paper_id='paper', status='ok', retrieval_mode='B4',
            evidence=group_chunks_by_parent([(chunk, 1) for chunk in available]))
    result = await run_answering('r', 'paper', 'owner', 'Which dataset and test F1?', method_id='P1',
        chunks=chunks, source_version='v1', retrieve=retrieve, gateway=TwoQueryGateway('repair'))
    assert len(started) == 2
    assert result.answering_metadata.stop_reason == 'corrected'
    assert result.answering_metadata.recovery_rounds == 1
    assert result.answering_metadata.correction_count == 1
    assert '78.4' in result.answer_blocks[-1].text


def test_validate_quote_resolves_unique_hash_or_prefix_within_bound_span():
    import hashlib
    from backend.app.agent.schemas import EvidenceQuote, EvidenceSpan, EvidenceView
    from backend.app.retrieval.context import quote_candidates
    from backend.app.agent.verification import validate_quote

    text = '5.81 first table row sentence. Second detail sentence here.'
    span = EvidenceSpan(
        span_id='sp1',
        paper_id='p',
        owner_id='owner',
        source_version='v1',
        parent_passage_id='p_1',
        offset_start=0,
        offset_end=len(text),
        text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),
        locator={},
        source_type='paper',
    )
    view = EvidenceView(spans=[span], context_hash='0' * 64, parent_ids=['p_1'], token_estimate=0)
    cands = quote_candidates(span)
    assert len(cands) >= 2
    h1 = cands[0]['quote_id'].split('_', 1)[1]
    # Shifted qN index with unique hash suffix resolves cleanly inside bound span
    shifted = EvidenceQuote(passage_id='p_1', span_id='sp1', quote_id=f'q2_{h1}')
    validate_quote(shifted, view)
    assert shifted.quote_id == cands[0]['quote_id']
    assert shifted.quote == cands[0]['quote']
    # Omitted hash suffix or non-hex OCR token resolves by unique qN index
    bare = EvidenceQuote(passage_id='p_1', span_id='sp1', quote_id='q1')
    validate_quote(bare, view)
    assert bare.quote_id == cands[0]['quote_id']
    ocr = EvidenceQuote(passage_id='p_1', span_id='sp1', quote_id='q1_5.81')
    validate_quote(ocr, view)
    assert ocr.quote_id == cands[0]['quote_id']
    # Wrong 8-hex hash or out-of-range index still fails
    for bad in ('q1_deadbeef', 'q99', 'q99_deadbeef', 'quote_unknown'):
        with pytest.raises(ValueError):
            validate_quote(EvidenceQuote(passage_id='p_1', span_id='sp1', quote_id=bad), view)


def test_parse_stage_content_repairs_combined_math_escapes_and_control_chars():
    import json
    from backend.app.providers.client import parse_stage_content

    # Control char (unescaped newline) BEFORE invalid \escape inside JSON string + think block + 3 recovery_queries
    raw = (
        '<think>internal reasoning</think>\n'
        '{"verification_report":{"schema_version":"1","draft_hash":"' + ('a' * 64) + '","context_hash":"' + ('b' * 64) + '",'
        '"aspects":[{"aspect_id":"a1","text":"Q","evidence_sufficiency":"insufficient","answer_coverage":"missing","claim_ids":[],"quotes":[],"missing_detail":"line1\nline2 with \\alpha"}],'
        '"claims":[],"recovery_queries":['
        '{"query_id":"q1","query":"k1","target_aspect_ids":["a1"]},'
        '{"query_id":"q2","query":"k2","target_aspect_ids":["a1"]},'
        '{"query_id":"q3","query":"k3","target_aspect_ids":["a1"]}'
        ']}}'
    )
    parsed = parse_stage_content(raw, 'audit0', bindings={'draft_hash': 'a' * 64, 'context_hash': 'b' * 64})
    report = parsed['verification_report']
    assert len(report.recovery_queries) == 3
    assert r'\alpha' in report.aspects[0].missing_detail

    draft_raw = json.dumps({
        'answer_draft': {
            'claims': [{'claim_id': 'c1', 'text': 'Paper reports X.', 'evidence_ids': ['p1']}],
            'disposition': 'answered',
            'follow_ups': ['', 'ok', 'What is the next ablation step?', 'Another valid question?', 'Extra question three?', 'Fourth question ignored?'],
        }
    })
    parsed_draft = parse_stage_content(draft_raw, 'draft0')['answer_draft']
    assert parsed_draft.follow_ups == ['What is the next ablation step?', 'Another valid question?', 'Extra question three?']

    # Proposal omitting basis_claim_ids binds to matching finding claim in same draft; lone proposals still fail
    prop_raw = json.dumps({
        'answer_draft': {
            'claims': [
                {'claim_id': 'c1', 'text': 'Paper reports quadratic cost.', 'evidence_ids': ['p1'], 'kind': 'finding'},
                {'claim_id': 'c2', 'text': 'We could test linear kernels.', 'evidence_ids': ['p1'], 'kind': 'proposal'},
            ],
            'disposition': 'answered',
        }
    })
    parsed_prop = parse_stage_content(prop_raw, 'draft0')['answer_draft']
    assert parsed_prop.claims[1].basis_claim_ids == ['c1']
    lone_prop_raw = json.dumps({
        'answer_draft': {
            'claims': [{'claim_id': 'c1', 'text': 'We could test linear kernels.', 'evidence_ids': ['p1'], 'kind': 'proposal'}],
            'disposition': 'answered',
        }
    })
    with pytest.raises(RuntimeError):
        parse_stage_content(lone_prop_raw, 'draft0')
