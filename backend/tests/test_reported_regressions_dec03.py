"""Regressions traced to actual failed conversations on December 3."""
import asyncio
import time

import pytest

from backend.app.providers.client import stage_response_format, parse_stage_content
from backend.app.retrieval import scholarly


def test_reader_table_preserves_blank_columns_and_merged_headers():
    from bs4 import BeautifulSoup
    from backend.app.catalog_reader import _source_text
    table = BeautifulSoup('''<figure><figcaption>Table 3: Ablations.</figcaption><table>
      <tr><th rowspan="2">Variant</th><th>Dropout</th><th>Smoothing</th><th>PPL</th></tr>
      <tr><td></td><td>0.0</td><td>4.67</td></tr>
      <tr><td>base</td><td>0.1</td><td>0.1</td><td>4.92</td></tr>
      <tr><td></td><td>0.0</td><td></td><td>5.77</td></tr>
    </table></figure>''', 'html.parser').figure
    text = _source_text(table)
    assert '| Variant | Dropout | Smoothing | PPL |' in text
    rows = [[cell.strip() for cell in line.split('|')[1:-1]] for line in text.splitlines() if line.startswith('|')]
    assert ['Variant', '', '0.0', '4.67'] in rows
    assert ['', '0.0', '', '5.77'] in rows
    assert 'Table 3: Ablations.' in text


@pytest.mark.parametrize('question', [
    'Giải thích ngắn tại sao metric này tăng.',
    'Trả lời ngắn thôi, mình đang mệt.',
    'Nói thật ngắn về hạng của ma trận.',
])
def test_brief_vietnamese_requests_override_default_deep_derivation(question):
    from backend.app.agent.skills import resolve_workflow
    assert resolve_workflow(question, planned_skills=['derive'], planned_depth='deep').depth == 'concise'


@pytest.mark.parametrize('stage', ['draft0', 'correction1'])
def test_draft_wire_contract_prevents_citation_overflow_without_dropping_sources(stage):
    schema = stage_response_format(stage)['json_schema']['schema']['properties']['answer_draft']
    claim = schema['properties']['claims']['items']
    assert claim['properties']['evidence_ids']['maxItems'] == 10
    assert claim['properties']['basis_claim_ids']['maxItems'] == 8
    assert schema['properties']['claims']['maxItems'] == 16
    # Local validation must still reject an invalid provider, never truncate citations.
    import json
    with pytest.raises(RuntimeError):
        parse_stage_content(json.dumps({'answer_draft': {'claims': [
            {'claim_id': 'c1', 'text': 'Combined statement', 'evidence_ids': ['p'+str(i) for i in range(11)]}
        ]}}), stage)


def test_final_audit_cannot_generate_another_recovery_request():
    schema = stage_response_format('audit1')['json_schema']['schema']['properties']['verification_report']
    assert schema['properties']['recovery_queries']['maxItems'] == 0


@pytest.mark.asyncio
async def test_scholarly_timeout_is_one_search_budget_and_outage_is_not_retried_per_query(monkeypatch):
    scholarly._SCHOLARLY_CACHE.clear()
    api_calls = []
    async def unavailable(url, *args, **kw):
        if 'export.' in url:
            api_calls.append(url)
        await asyncio.sleep(1)
    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, *args, **kw): await asyncio.sleep(1)
    monkeypatch.setattr('backend.app.catalog.fetch_document', unavailable)
    monkeypatch.setattr('httpx.AsyncClient', Client)
    start = time.monotonic()
    for query in ['adaptive retrieval generation', 'selective retrieval generation']:
        assert await scholarly.search_external_scholarly(query, timeout_seconds=.06, force_mock=False) == []
    assert time.monotonic()-start < .20
    assert len(api_calls) == 1


@pytest.mark.asyncio
async def test_ambiguous_acronym_cannot_use_its_own_name_as_topic_confirmation(monkeypatch):
    monkeypatch.setenv('MOCK_PROVIDERS', 'false')
    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    solar = scholarly.ScholarlyPaper(paper_id='doi:solar', title='Flare Observations',
        abstract='A flare is a release of solar energy. Coronal sources appear before the hard X-ray emission in chromospheric footpoints.',
        url='https://doi.org/solar')
    async def search(*args, **kw): return [(solar, 9000)]
    monkeypatch.setattr(scholarly, 'search_openalex_works', search)
    for context in ['FLARE adaptive retrieval generation',
                    'FLARE when to retrieve sources before generation; compare costs and evidence']:
        assert await scholarly.resolve_primary_paper('FLARE', context) is None


@pytest.mark.asyncio
async def test_requested_test_scores_admit_relevant_test_table_beside_dev_results():
    from backend.app.core.schemas import ParagraphInput
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.retrieval.hybrid import retrieve_hybrid
    paragraphs = [
        ParagraphInput(id='dev', section_id='s', section_path='Results', order=0,
            text='Table 6: Dev scores. RAG-Sequence RAG-Token Natural Questions Exact Match 44.0 43.5.'),
        ParagraphInput(id='test', section_id='s', section_path='Results', order=1,
            text='Table 1: Open-Domain QA Test Scores. RAG-Token RAG-Sequence NQ 44.1 44.5.'),
        ParagraphInput(id='unrelated', section_id='s', section_path='Results', order=2,
            text='Table 2: Test scores. Solar coronal energy 9000.'),
    ]
    chunks = chunk_paper(paragraphs, paper_id='p')
    result = await retrieve_hybrid(query='RAG-Sequence RAG-Token Exact Match on the test Natural Questions set',
        chunks=chunks, mode='B1', top_k=1, request_id='r', paper_id='p')
    assert [e.parent_passage_id for e in result.evidence] == ['test']
