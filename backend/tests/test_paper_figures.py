"""Numbered paper figures must survive ingestion and targeted retrieval."""
import time

import pytest

from backend.app.catalog import CatalogPaper
from backend.app.catalog_reader import parse_reader
from backend.app.retrieval.bm25 import BM25Index
from backend.app.retrieval.chunking import chunk_paper
from backend.app.retrieval.hybrid import retrieve_hybrid


def paper():
    return CatalogPaper(id='1706.03762v7', title='Attention Is All You Need', authors=['A'],
        abstract='Attention', published='2017-06-12', categories=['cs.CL'], primary_category='cs.CL',
        html_url='https://arxiv.org/html/1706.03762v7', abstract_url='https://arxiv.org/abs/1706.03762v7')


def test_reader_keeps_figure_pixels_linked_to_caption():
    doc = parse_reader(paper(), '''<article class="ltx_document"><section id="S3"><h2>Architecture</h2>
        <figure id="S3.F1"><img src="1706.03762v7/Figures/model.png">
        <figcaption>Figure 1: The Transformer - model architecture.</figcaption></figure>
        </section></article>''', time.time(), 'live')
    fig = doc.ingest.paragraphs[0]
    assert fig.locator.model_dump().get('figure_label') == 'Figure 1'
    assert fig.locator.model_dump().get('image_urls') == ['https://arxiv.org/html/1706.03762v7/Figures/model.png']


@pytest.mark.asyncio
@pytest.mark.parametrize('question', ['ảnh 1 là gì?', 'hình 1 là gì?', 'Explain Fig. 1', 'What is Figure 1?'])
async def test_numbered_figure_beats_unrelated_lexical_results(question):
    from backend.app.core.schemas import ParagraphInput
    paragraphs = [ParagraphInput(id=f'p{i}', section_id='s', section_path='Intro', order=i,
        text='Explain what is ảnh hình 1 là gì? Many unrelated research methods.') for i in range(8)]
    paragraphs.append(ParagraphInput(id='S3.F1', section_id='s', section_path='Architecture', order=9,
        text='Figure 1: The Transformer - model architecture.', source_locator={'element_id':'S3.F1'}))
    chunks = chunk_paper(paragraphs, paper_id='p')
    result = await retrieve_hybrid(question, chunks, BM25Index(chunks), mode='B1', top_k=1)
    assert result.evidence[0].parent_passage_id == 'S3.F1'


def test_figure_numbers_are_exact_and_prose_references_are_not_captions():
    from backend.app.retrieval.figures import requested_figures, figure_number
    from backend.app.core.schemas import ParagraphInput
    paragraphs = [ParagraphInput(id='intro', section_id='s', section_path='Intro', order=0,
        text='As shown in Figure 1, the model uses attention.'),
        ParagraphInput(id='F10', section_id='s', section_path='Appendix', order=1,
        text='Figure 10: Another model.', source_locator={'element_id':'S4.F10'})]
    chunks = chunk_paper(paragraphs)
    assert [figure_number(c) for c in chunks] == [None, '10']
    assert requested_figures('hình số 1 và Fig. 10, ảnh S2') == ['1','10','S2']
    assert requested_figures('What is positional encoding?') == []


def seed_figure(*, pixels=True):
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.schemas import PaperIngestRequest
    req = PaperIngestRequest(title=paper().title, arxiv_id='1706.03762', version='v7',
        canonical_url=paper().html_url, paragraphs=[dict(id='F1', section_id='s', section_path='Architecture',
        text='Figure 1: The Transformer - model architecture.', source_locator={'element_id':'S3.F1',
        **({'figure_label':'Figure 1','image_urls':['https://arxiv.org/html/1706.03762v7/Figures/model.png']} if pixels else {})})])
    chunks = chunk_paper(req.paragraphs, paper_id='p')
    store_paper_and_chunks('p','owner',req,'hash',chunks)
    return chunks


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy', [False, True])
async def test_paper_pixels_reach_vision_with_provenance_and_exact_source_edition(monkeypatch, legacy):
    from backend.app.agent.paper_figures import extract_paper_figures
    from backend.app.agent.model_router import ModelRouter
    from backend.app.agent.schemas import ImageInput
    from backend.app.providers.client import VisionClient
    from backend.tests.test_image_chat import PNG
    chunks = seed_figure(pixels=not legacy)
    fetched, viewed = [], []
    async def reader(pid):
        fetched.append(pid)
        return parse_reader(paper(), '''<article class="ltx_document"><figure id="S3.F1">
            <img src="1706.03762v7/Figures/model.png"><figcaption>Figure 1: Model architecture.</figcaption></figure></article>''', time.time(), 'live')
    async def image(url):
        viewed.append(url)
        return ImageInput(data_url=PNG)
    async def extract(self, **kwargs):
        assert 'Figure 1' in kwargs['messages'][1]['content'][0]['text']
        return {'observations':[{'image_index':0,'readable':True,'observations':'Visible encoder and decoder with arrows.', 'uncertainty':[]}],
            'usage_details':{'input_tokens':120,'output_tokens':30}}
    monkeypatch.setattr('backend.app.catalog_reader.get_reader', reader)
    monkeypatch.setattr('backend.app.agent.paper_figures.load_figure_image', image)
    monkeypatch.setattr(VisionClient, 'extract', extract)
    router = ModelRouter()
    spans, notices = await extract_paper_figures('ảnh 1 là gì?',chunks=chunks,paper_id='p',owner_id='owner',run_id='r',request_id='q',router=router,deadline=time.monotonic()+90)
    assert len(spans) == 1 and not notices
    assert fetched == (['1706.03762v7'] if legacy else [])
    assert viewed == ['https://arxiv.org/html/1706.03762v7/Figures/model.png']
    span = spans[0]
    assert span.paper_id == 'p' and span.owner_id == 'owner' and span.source_type == 'attachment'
    assert 'Machine-interpreted paper figure' in span.text and span.source_title.startswith('Figure 1')
    assert span.source_url == viewed[0] and span.locator.figure_label == 'Figure 1'
    assert router.attempts[0].stage == 'vision' and router.attempts[0].input_tokens == 120
    assert span.text_hash == __import__('hashlib').sha256(span.text.encode()).hexdigest()


@pytest.mark.asyncio
async def test_paper_figure_failures_preserve_caption_and_cancellation(monkeypatch):
    import asyncio
    from backend.app.agent.paper_figures import extract_paper_figures
    from backend.app.agent.model_router import ModelRouter
    chunks = seed_figure()
    async def broken(*args):
        raise OSError('image unavailable')
    monkeypatch.setattr('backend.app.agent.paper_figures.load_figure_image', broken)
    kwargs = dict(chunks=chunks,paper_id='p',owner_id='owner',run_id='r',request_id='q',router=ModelRouter(),deadline=time.monotonic()+90)
    spans, notices = await extract_paper_figures('Explain Figure 1', **kwargs)
    assert not spans and 'pixels could not be read' in notices[0]
    assert chunks[0].text.startswith('Figure 1:')
    # Ownership is checked before any request for pixels.
    spans, notices = await extract_paper_figures('Explain Figure 1', **{**kwargs, 'owner_id':'intruder'})
    assert not spans and not notices
    async def cancelled(*args):
        raise asyncio.CancelledError()
    monkeypatch.setattr('backend.app.agent.paper_figures.load_figure_image', cancelled)
    with pytest.raises(asyncio.CancelledError):
        await extract_paper_figures('Explain Figure 1', **kwargs)


def test_figure_downloads_stay_on_the_exact_official_paper_path():
    from backend.app.agent.paper_figures import allowed_figure_url
    good = 'https://arxiv.org/html/1706.03762v7/Figures/model.png'
    assert allowed_figure_url(good, '1706.03762', 'v7')
    for bad in [good.replace('arxiv.org','localhost'), good.replace('v7/','v6/'),
                good.replace('v7/','v70/'), good.replace('/Figures/','/%2e%2e/'),
                good+'?redirect=http://localhost', 'http://arxiv.org/html/1706.03762v7/x.png']:
        assert not allowed_figure_url(bad, '1706.03762', 'v7')


@pytest.mark.asyncio
@pytest.mark.parametrize('visible', ['The diagram contains <reasoning>found Nintendo</reasoning>.',
    'The figure has a label <reasoning> then a text box.'])
async def test_visible_reasoning_labels_inside_figure_json_are_source_data(monkeypatch, visible):
    import json
    from backend.app.providers.client import VisionClient
    from backend.app.core.config import get_settings
    settings = get_settings()
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {'model':settings.models.vision,'choices':[{'finish_reason':'stop','message':{'content':json.dumps({
                'observations':[{'image_index':0,'readable':True,'observations':visible,'uncertainty':[]}]})}}]}
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def post(self,*args,**kwargs): return Response()
    monkeypatch.setattr('backend.app.providers.client._provider_http_client',lambda *a,**kw:Client())
    result = await VisionClient(mock=False).extract(model=settings.models.vision,messages=[])
    assert result['observations'][0]['observations'] == visible
