"""Attachment preprocessing at the authenticated chat and provider boundaries."""
import pytest
import httpx
from backend.app.agent.schemas import AgentRunRequest
from backend.app.cache.paper_store import store_paper_and_chunks
from backend.app.core.schemas import PaperIngestRequest
from backend.app.retrieval.chunking import chunk_paper
from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run

# Nonblank source fixture; provider observations remain controlled at its contract.
import base64,io
from PIL import Image,ImageDraw
_pixels=Image.new('RGB',(120,60),'white');ImageDraw.Draw(_pixels).text((8,8),'LUMEN 37',fill='black')
_buffer=io.BytesIO();_pixels.save(_buffer,format='PNG')
PNG='data:image/png;base64,'+base64.b64encode(_buffer.getvalue()).decode()

@pytest.mark.asyncio
@pytest.mark.parametrize('deep',[False,True])
async def test_image_observations_reach_answering_without_becoming_paper_quotes(deep,monkeypatch):
    from backend.app.providers.client import VisionClient
    from backend.app.agent.self_healing import run_answering
    from backend.app.agent.schemas import AgentResult, AnswerBlock, RunState
    from backend.app.agent.scope import ResearchPlan
    req=PaperIngestRequest(title='Unrelated paper',arxiv_id='2410.12345v2',canonical_url='https://arxiv.org/html/2410.12345v2',
        sections=[dict(id='s',heading='Intro',path='Intro',order=0)],paragraphs=[dict(id='p',section_id='s',section_path='Intro',order=0,text='This paper concerns unrelated robots.')])
    store_paper_and_chunks('paper','owner',req,'hash',chunk_paper(req.paragraphs,paper_id='paper'))
    calls=[]
    async def extract(self,**kwargs):
        calls.append(kwargs)
        return {'observations':[{'image_index':0,'readable':True,'observations':'Visible text: LUMEN 37.','uncertainty':[]}],
            'usage':{'input_tokens':100,'output_tokens':30},'usage_details':{'input_tokens':100,'output_tokens':30}}
    async def plan(request,*args,**kw):
        assert not request.images  # chat model receives text only.
        assert 'LUMEN 37' in args[-1]
        return ResearchPlan(scope='paper',paper_query='visible text',language='en')
    async def answer(*args,**kwargs):
        spans=kwargs['supplemental_spans']; assert spans and spans[0].source_type=='attachment'
        assert 'LUMEN 37' in spans[0].text and spans[0].owner_id=='owner'
        return AgentResult(run_id=args[0],paper_id=args[1],status=RunState.COMPLETED,
            serving_model='chat-model',answer_blocks=[AnswerBlock(text='The image reads LUMEN 37.')])
    monkeypatch.setattr(VisionClient,'extract',extract)
    monkeypatch.setattr('backend.app.agent.scope.plan_research',plan)
    monkeypatch.setattr('backend.app.agent.runs.run_answering',answer)
    request=AgentRunRequest(request_id='image',paper_id='paper',question='What text is in my image?',images=[{'data_url':PNG}],deep_research=deep)
    initial,new,conflict=await create_or_get_run(request,'owner')
    await _active_run_tasks[('owner',initial.run_id)]
    final=get_run(initial.run_id,'owner')
    assert final.status.value=='completed'
    assert len(calls)==1
    repeat,new,conflict=await create_or_get_run(request,'owner')
    assert not new and not conflict and repeat.run_id==initial.run_id and len(calls)==1
    changed = request.model_copy(update={'images':[]})
    _,new,conflict=await create_or_get_run(changed,'owner')
    assert conflict and not new and len(calls)==1
    from backend.app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        private = await client.get('/api/v1/agent/runs/'+initial.run_id,headers={'Authorization':'Bearer intruder'})
        assert private.status_code == 404


@pytest.mark.asyncio
async def test_aggregate_image_bytes_rejected_at_api_before_any_vision_call(monkeypatch):
    import random
    from backend.app.main import app
    from backend.app.providers.client import VisionClient
    rng=random.Random(37)
    image=Image.frombytes('RGB',(400,300),rng.randbytes(400*300*3));buffer=io.BytesIO();image.save(buffer,format='PNG')
    encoded='data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode()
    assert 320*1024 < len(buffer.getvalue()) < 512*1024
    async def forbidden(*args,**kwargs):pytest.fail('Oversized aggregate reached the provider')
    monkeypatch.setattr(VisionClient,'extract',forbidden)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        response=await client.post('/api/v1/agent/runs',headers={'Authorization':'Bearer owner'},json={
            'request_id':'oversized-images','paper_id':'p','question':'Read these images.',
            'images':[{'data_url':encoded}]*5})
    assert response.status_code==422
    assert '1600 KiB' in response.text


@pytest.mark.asyncio
async def test_visual_serial_code_is_not_programming_request(monkeypatch):
    """Scope consumes attributed text without sending pixels to the generator."""
    from backend.app.agent.scope import plan_research
    from backend.app.agent.model_router import ModelRouter
    from backend.app.providers.client import LLMClient
    import time
    async def generated(*args,**kwargs):
        return {'research_plan':{'scope':'refuse','language':'en','refusal_note':'Cannot write code.'}}
    monkeypatch.setattr('backend.app.agent.scope.generate_bounded',generated)
    plan=await plan_research(AgentRunRequest(request_id='serial',paper_id='p',question='Read the code and temperature in the image.'),
        'Paper',ModelRouter(),LLMClient(),time.monotonic()+60,'owner','run',
        'Machine-interpreted attachment evidence (not a verified paper quotation).\nORBIT-731; Temperature: 18.4 C')
    assert plan.scope=='paper'


@pytest.mark.asyncio
@pytest.mark.parametrize('deep',[False,True])
async def test_featureless_numeric_image_requests_clarification_without_hallucinated_ocr(deep,monkeypatch):
    from backend.app.agent.vision import extract_attachments
    from backend.app.agent.model_router import ModelRouter
    from backend.app.providers.client import VisionClient
    from backend.app.core.config import get_settings
    import time
    blank=Image.new('RGB',(400,200),'#a4a4a4');buffer=io.BytesIO();blank.save(buffer,format='PNG')
    from backend.app.agent.schemas import ImageInput
    image=ImageInput(data_url='data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode())
    async def no_ocr(*args,**kwargs):pytest.fail('A featureless image cannot establish visible digits')
    monkeypatch.setattr(VisionClient,'extract',no_ocr)
    result=await extract_attachments([image],'What exact number is written in this image?',owner_id='owner',run_id='r',request_id='q',router=ModelRouter(settings=get_settings()),deadline=time.monotonic()+60)
    assert result==[]


@pytest.mark.asyncio
@pytest.mark.parametrize('deep',[False,True])
async def test_image_grounding_survives_empty_paper_retrieval(deep):
    from backend.app.agent.self_healing import run_answering
    from backend.app.agent.research import research_settings
    from backend.app.agent.schemas import EvidenceSpan
    from backend.app.core.schemas import EvidenceResult
    from backend.app.core.config import get_settings
    from backend.app.providers.client import LLMClient
    import hashlib
    text='Machine-interpreted attachment evidence. Visible text: LUMEN 37.'
    span=EvidenceSpan(span_id='imgsp_known',parent_passage_id='img_known',paper_id='attachment_known',owner_id='owner',source_version='fixture-image-sha',offset_start=0,offset_end=len(text),text=text,text_hash=hashlib.sha256(text.encode()).hexdigest(),locator={},source_type='attachment')
    async def retrieve(**kw):return EvidenceResult(request_id='q',paper_id='paper',status='ok',retrieval_mode='B4',evidence=[])
    class Gateway(LLMClient):
        async def stream_markdown(self,**kw):
            return {'text':'The attached image reads LUMEN 37 [img_known].','usage':{'input_tokens':100,'output_tokens':20},'finish_reason':'stop'}
    result=await run_answering('r','paper','owner','What does the image say?',settings=research_settings(get_settings(),'concise',deep_research=deep),
        chunks=[],source_version='v1',retrieve=retrieve,gateway=Gateway(),supplemental_spans=[span],stream_tokens=not deep,deep_research=deep)
    assert result.status.value in {'completed','partial'}
    assert 'LUMEN 37' in ' '.join(b.text for b in result.answer_blocks)
    assert result.evidence and all(e.source_type=='attachment' for e in result.evidence)


@pytest.mark.asyncio
async def test_plan_research_normalizes_excess_image_notes_even_when_images_stripped(monkeypatch):
    from backend.app.agent.scope import plan_research
    from backend.app.agent.model_router import ModelRouter
    from backend.app.providers.client import LLMClient
    import time

    async def generated(*args, **kwargs):
        return {
            'research_plan': {
                'scope': 'paper',
                'language': 'vi',
                'clarifying_question': 'ignored stray note',
                'paper_query': 'table verification single hop multi hop',
                'image_notes': ['Section 1', 'Section 2', 'Section 3', 'Section 4'],
                'acknowledgment': 'Tôi sẽ giải thích ảnh bạn vừa gửi.',
            }
        }

    monkeypatch.setattr('backend.app.agent.scope.generate_bounded', generated)
    plan = await plan_research(
        AgentRunRequest(request_id='img-notes', paper_id='p', question='giait thích cho tôi ảnh này'),
        'MultiTableQA',
        ModelRouter(),
        LLMClient(),
        time.monotonic() + 60,
        'owner',
        'run',
        'Machine-interpreted attachment evidence (not a verified paper quotation). Attachment 1.\n(i) TFV\n(ii) STQA\n(iii) MTQA',
        attachment_count=1,
    )
    assert plan.scope == 'paper'
    assert plan.language == 'vi'
    assert plan.clarifying_question == ''
    assert len(plan.image_notes) == 1
    assert 'Section 4' in plan.image_notes[0]


@pytest.mark.asyncio
async def test_vision_client_repairs_unescaped_latex_in_observations(monkeypatch):
    from backend.app.core.config import get_settings
    from backend.app.providers.client import VisionClient

    monkeypatch.setenv('API_URL', 'https://api.example.test')
    monkeypatch.setenv('API_KEY', 'sk-test')
    monkeypatch.setenv('VISION_MODEL', 'vision-model')
    monkeypatch.setenv('MOCK_PROVIDERS', 'false')
    get_settings.cache_clear()

    raw_json = (
        '{"observations":[{"image_index":0,"readable":true,'
        '"observations":"Formula $\\frac{\\alpha}{\\beta}$ in table",'
        '"uncertainty":[]}]}'
    ).replace('\\\\', '\\')

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                'model': 'vision-model',
                'usage': {'prompt_tokens': 120, 'completion_tokens': 45},
                'choices': [{'finish_reason': 'stop', 'message': {'content': raw_json}}],
            }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return FakeResp()

    monkeypatch.setattr('backend.app.providers.client._provider_http_client', lambda *a, **kw: FakeClient())
    client = VisionClient(mock=False)
    out = await client.extract(
        model='vision-model',
        messages=[{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': PNG}}]}],
    )
    assert out['observations'][0]['readable'] is True
    assert 'Formula' in out['observations'][0]['observations']


@pytest.mark.asyncio
async def test_extract_attachments_processes_five_images_strictly_sequentially(monkeypatch):
    import asyncio
    import time
    from backend.app.agent.model_router import ModelRouter
    from backend.app.agent.schemas import ImageInput
    from backend.app.agent.vision import extract_attachments
    from backend.app.core.config import get_settings
    from backend.app.providers.client import VisionClient

    images = [ImageInput(name=f'fig-{i + 1}.png', data_url=PNG) for i in range(5)]
    in_flight = 0
    max_in_flight = 0
    seen_calls: list[dict] = []
    progress_events: list[tuple[int, int]] = []

    async def fake_extract(self, *, model, messages, max_tokens=2048, timeout_seconds=120):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.01)
            user_parts = messages[-1]['content']
            image_parts = [p for p in user_parts if isinstance(p, dict) and p.get('type') == 'image_url']
            assert len(image_parts) == 1
            call_idx = len(seen_calls)
            seen_calls.append({'model': model, 'max_tokens': max_tokens})
            return {
                'observations': [{
                    'image_index': 0,
                    'readable': True,
                    'observations': f'Observation for fig-{call_idx + 1}',
                    'uncertainty': [],
                }],
                'usage': {'input_tokens': 110, 'output_tokens': 40},
                'usage_details': {'input_tokens': 110, 'output_tokens': 40},
                'returned_model': model,
            }
        finally:
            in_flight -= 1

    monkeypatch.setattr(VisionClient, 'extract', fake_extract)
    router = ModelRouter(settings=get_settings())
    spans = await extract_attachments(
        images,
        'Compare all five figures.',
        owner_id='owner',
        run_id='run-seq-5',
        request_id='req-seq-5',
        router=router,
        deadline=time.monotonic() + 60,
        on_progress=lambda idx, total: progress_events.append((idx, total)),
    )

    assert len(seen_calls) == 5
    assert max_in_flight == 1
    assert progress_events == [(1, 5), (2, 5), (3, 5), (4, 5), (5, 5)]
    assert [s.source_title for s in spans] == [f'Image {i + 1}: fig-{i + 1}.png' for i in range(5)]
    for i, s in enumerate(spans):
        assert f'Attachment {i + 1}.' in s.text
        assert f'Observation for fig-{i + 1}' in s.text
    assert len(router.attempts) == 5
    assert router.llm_attempt_count() == 0


@pytest.mark.asyncio
async def test_vision_client_normalizes_vision_model_schema_slips_and_preserves_truncation(monkeypatch):
    from backend.app.core.config import get_settings
    from backend.app.providers.client import StagePayloadError, VisionClient

    monkeypatch.setenv('API_URL', 'https://api.example.test')
    monkeypatch.setenv('API_KEY', 'sk-test')
    monkeypatch.setenv('VISION_MODEL', 'vision-model')
    monkeypatch.setenv('MOCK_PROVIDERS', 'false')
    get_settings.cache_clear()

    payload_content = (
        'Here is the extracted JSON:\n```json\n'
        '{"image_index": 1, "readable": true, "observation": ["Row A = 94.2%", "Row B = 91.0%"], '
        '"uncertainty": "Small axis label", "title": "Figure 2"}\n```'
    )
    finish_reason = 'stop'

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                'model': 'vision-model',
                'usage': {'prompt_tokens': 120, 'completion_tokens': 45},
                'choices': [{'finish_reason': finish_reason, 'message': {'content': payload_content}}],
            }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return FakeResp()

    monkeypatch.setattr('backend.app.providers.client._provider_http_client', lambda *a, **kw: FakeClient())
    client = VisionClient(mock=False)
    out = await client.extract(
        model='vision-model',
        messages=[{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': PNG}}]}],
    )
    assert out['observations'] == [{
        'image_index': 0,
        'readable': True,
        'observations': 'Row A = 94.2%\nRow B = 91.0%',
        'uncertainty': ['Small axis label'],
    }]

    finish_reason = 'length'
    with pytest.raises(StagePayloadError) as exc_info:
        await client.extract(
            model='vision-model',
            messages=[{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': PNG}}]}],
        )
    assert exc_info.value.finish_reason == 'length'


@pytest.mark.asyncio
async def test_extract_attachments_retries_single_image_once_on_stage_payload_error(monkeypatch):
    import time
    from backend.app.agent.model_router import ModelRouter
    from backend.app.agent.schemas import ImageInput
    from backend.app.agent.vision import extract_attachments
    from backend.app.core.config import get_settings
    from backend.app.providers.client import StagePayloadError, VisionClient

    images = [ImageInput(name=f'fig-{i + 1}.png', data_url=PNG) for i in range(3)]
    attempts_by_call = 0

    async def flaky_extract(self, *, model, messages, max_tokens=2048, timeout_seconds=120):
        nonlocal attempts_by_call
        attempts_by_call += 1
        # Call 1 = img 0 ok; Call 2 = img 1 fails once with StagePayloadError; Call 3 = img 1 retry ok; Call 4 = img 2 ok
        if attempts_by_call == 2:
            raise StagePayloadError(
                'Malformed visual extraction contract',
                {'input_tokens': 100, 'output_tokens': 50},
                'error',
                model,
            )
        return {
            'observations': [{
                'image_index': 0,
                'readable': True,
                'observations': f'Recovered call {attempts_by_call}',
                'uncertainty': [],
            }],
            'usage': {'input_tokens': 100, 'output_tokens': 40},
            'usage_details': {'input_tokens': 100, 'output_tokens': 40},
            'returned_model': model,
        }

    monkeypatch.setattr(VisionClient, 'extract', flaky_extract)
    router = ModelRouter(settings=get_settings())
    spans = await extract_attachments(
        images,
        'Explain these 3 figures.',
        owner_id='owner',
        run_id='run-retry-img',
        request_id='req-retry-img',
        router=router,
        deadline=time.monotonic() + 60,
    )

    assert attempts_by_call == 4
    assert len(spans) == 3
    assert 'Recovered call 1' in spans[0].text
    assert 'Recovered call 3' in spans[1].text
    assert 'Recovered call 4' in spans[2].text
    assert len(router.attempts) == 4
    assert router.llm_attempt_count() == 0
