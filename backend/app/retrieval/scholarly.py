"""External scholarly literature retrieval client for Semagist.

Queries arXiv and Semantic Scholar APIs to retrieve relevant research papers,
extract titles, authors, abstracts, URLs, and convert them to EvidenceItems.

Includes a bounded live-result cache. Fixtures are available only in explicit
mock mode; an unavailable live source never becomes synthetic evidence.
"""

from typing import Any, Dict, List, Optional, Tuple
import math
import xml.etree.ElementTree as ET
import re
import time
import asyncio
import weakref
from pydantic import BaseModel, Field
import httpx

from backend.app.core.config import get_settings
from backend.app.core.schemas import EvidenceItem, SourceLocation


class ScholarlyPaper(BaseModel):
    """Normalized metadata for an external scholarly paper."""
    paper_id: str
    title: str
    authors: List[str] = Field(default_factory=list)
    year: Optional[int] = None
    abstract: str
    url: str
    source: str = "arxiv"

    def to_evidence_item(self, rank: int = 1) -> EvidenceItem:
        """Convert external paper into a Semagist EvidenceItem."""
        clean_id = re.sub(r"[^a-zA-Z0-9_.-]", "_", self.paper_id)
        passage_id = f"ext_{clean_id}"
        authors_str = ", ".join(self.authors[:3])
        if len(self.authors) > 3:
            authors_str += " et al."
        year_str = f" ({self.year})" if self.year else ""

        full_text = f"Title: {self.title}\nAuthors: {authors_str}{year_str}\nURL: {self.url}\nAbstract (not full text): {self.abstract[:6000]}"

        return EvidenceItem(
            passage_id=passage_id,
            parent_passage_id=passage_id,
            rank=rank,
            score=0.0,  # Provider ordering is not a calibrated relevance score.
            section_heading=f"External Paper: {self.title}",
            section_path="External Scholarly Literature",
            text=full_text,
            locator=SourceLocation(xpath=self.url, element_id=self.paper_id),
            contributing_chunks=[passage_id],
            paper_id=self.paper_id,
        )


# ponytail: process-local cache and pacing; use a shared limiter for multiple workers.
_SCHOLARLY_CACHE: Dict[str, tuple[float, List[ScholarlyPaper]]] = {}
_OPENALEX_CACHE: Dict[str, tuple[float, List[ScholarlyPaper]]] = {}
_ARXIV_LOCK = asyncio.Lock()
_HTML_LOCK = asyncio.Lock()
_last_arxiv_request = 0.0
_last_html_request = 0.0
_ARXIV_API_BACKOFF = weakref.WeakKeyDictionary()
_ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})(?:v\d+)?")


def title_matches(target, title):
    """Accept an exact title or a complete title prefix such as Longformer."""
    query, normalized = [' '.join(re.findall(r'\w+', value.casefold())) for value in (target, title)]
    if not query or not normalized:
        return False
    if query == normalized:
        return True
    if normalized.startswith(query+' '):
        return not normalized[len(query)+1:].split()[0].isdigit()
    words = normalized.split()
    return len(query) >= 7 and ' ' not in query and len(words) > 1 and query == words[0]+words[1]


def parse_arxiv_search(body):
    from bs4 import BeautifulSoup
    papers = []
    soup = BeautifulSoup(body, 'html.parser')
    for item in soup.select('li.arxiv-result'):
        link = item.select_one('.list-title a[href^="https://arxiv.org/abs/"]')
        title, abstract = item.select_one('.title'), item.select_one('.abstract-full')
        if not link or not title or not abstract:
            continue
        paper_id = link['href'].split('/abs/',1)[1]
        if not _ARXIV_ID.fullmatch(paper_id):
            continue
        for toggle in abstract.select('a, [class*="is-sr-only"]'):
            toggle.decompose()
        authors = [author.get_text(' ', strip=True) for author in item.select('.authors a')]
        date = item.select_one('.is-size-7')
        year = re.search(r'\b(?:19|20)\d{2}\b', date.get_text(' ', strip=True)) if date else None
        papers.append(ScholarlyPaper(paper_id='arxiv:'+paper_id, title=title.get_text(' ', strip=True),
            abstract=abstract.get_text(' ', strip=True), authors=authors, year=int(year[0]) if year else None,
            url='https://arxiv.org/abs/'+paper_id))
    return [paper for paper in papers if paper.title and paper.abstract]


async def lookup_scholarly_paper(target):
    """Resolve an explicit title, short title, or arXiv ID to a real record."""
    identifier = re.search(r'(?<![\w.])'+_ARXIV_ID.pattern+r'(?![\w.])', re.sub(r'10\.48550/arxiv\.', '', target, flags=re.I))
    if get_settings().mock_providers:
        if identifier:
            return next((paper for paper in OFFLINE_FIXTURE_PAPERS if paper.paper_id == 'arxiv:'+identifier[0]), None)
        return next((paper for paper in OFFLINE_FIXTURE_PAPERS if title_matches(target, paper.title)), None)
    from backend.app.catalog import fetch_document, matches_requested_id
    if identifier:
        from bs4 import BeautifulSoup
        url = 'https://arxiv.org/abs/'+identifier[0]
        document = await fetch_document(url, ttl=86400)
        soup = BeautifulSoup(document.body, 'html.parser')
        def meta(name):
            return [str(tag['content']) for tag in soup.select(f'meta[name="{name}"][content]')]
        ids = meta('citation_arxiv_id')
        title, abstract = meta('citation_title'), soup.select_one('blockquote.abstract')
        if not ids or not title or not abstract or not matches_requested_id(ids[0], re.sub(r'v\d+$', '', identifier[0])):
            return None
        year = (meta('citation_date') or [''])[0][:4]
        return ScholarlyPaper(paper_id='arxiv:'+identifier[0], title=title[0], authors=meta('citation_author'),
            abstract=re.sub(r'^Abstract:\s*', '', abstract.get_text(' ', strip=True)),
            year=int(year) if year.isdigit() else None, url=url)
    doi = re.search(r'\b10\.\d{4,9}/[-._;()/:A-Z0-9]+', target, re.I)
    if doi:
        return await lookup_crossref(doi[0].rstrip('.,;'))
    doc = await fetch_document('https://arxiv.org/search/', {'query':target,'searchtype':'title','abstracts':'show','order':''})
    matches = [paper for paper in parse_arxiv_search(doc.body) if title_matches(target, paper.title)]
    # A short model name can name multiple unrelated publications. Leave it
    # unresolved rather than attributing claims to the first search result.
    return matches[0] if len(matches) == 1 else None


async def lookup_crossref(doi):
    from urllib.parse import quote
    from bs4 import BeautifulSoup
    async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
        response = await client.get('https://api.crossref.org/works/'+quote(doi, safe=''))
        response.raise_for_status()
        record = response.json().get('message', {})
    if record.get('DOI','').casefold() != doi.casefold() or not record.get('title'):
        return None
    abstract = BeautifulSoup(record.get('abstract') or '', 'html.parser').get_text(' ', strip=True)
    if not abstract:
        return None
    authors = [' '.join(filter(None, [a.get('given'), a.get('family')])) for a in record.get('author', [])]
    date = record.get('issued', {}).get('date-parts', [[]])[0]
    return ScholarlyPaper(paper_id='doi:'+doi.casefold(), title=record['title'][0], authors=authors,
                          year=date[0] if date else None, abstract=abstract, url='https://doi.org/'+quote(doi, safe='/'),
                          source='crossref')


def _cache_results(key: str, papers: List[ScholarlyPaper]) -> List[ScholarlyPaper]:
    if len(_SCHOLARLY_CACHE) >= 128:
        _SCHOLARLY_CACHE.pop(next(iter(_SCHOLARLY_CACHE)))
    _SCHOLARLY_CACHE[key] = (time.monotonic(), papers)
    return papers

# Offline fixture papers for deterministic tests
OFFLINE_FIXTURE_PAPERS: List[ScholarlyPaper] = [
    ScholarlyPaper(
        paper_id="arxiv:2001.04451",
        title="Reformer: The Efficient Transformer",
        authors=["Nikita Kitaev", "Lukasz Kaiser", "Anselm Levskaya"],
        year=2020,
        abstract="Large Transformer models routinely achieve state-of-the-art results on a number of tasks but training these models can be prohibitively expensive, especially on long sequences. We present two techniques to improve the efficiency of Transformers: locality-sensitive hashing (LSH) attention replacing dot-product attention to reduce complexity from O(L^2) to O(L log L), and reversible residual layers preserving activations instead of storing them during backpropagation.",
        url="https://arxiv.org/abs/2001.04451",
        source="arxiv",
    ),
    ScholarlyPaper(
        paper_id="arxiv:2004.05150",
        title="Longformer: The Long-Document Transformer",
        authors=["Iz Beltagy", "Matthew E. Peters", "Arman Cohan"],
        year=2020,
        abstract="Transformer-based models are unable to process long sequences due to their self-attention operation scaling quadratically with sequence length. To address this limitation, we present Longformer with an attention mechanism that scales linearly with sequence length, making it easy to process documents of thousands of tokens or longer. Longformer's attention mechanism is a plug-and-play drop-in replacement for the standard self-attention and combines a local windowed attention with a task-motivated global attention.",
        url="https://arxiv.org/abs/2004.05150",
        source="arxiv",
    ),
    ScholarlyPaper(
        paper_id="arxiv:2205.14135",
        title="FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness",
        authors=["Tri Dao", "Daniel Y. Fu", "Stefano Ermon", "Atri Rudra", "Christopher Ré"],
        year=2022,
        abstract="Transformers are slow and memory-hungry on long sequences, since the time and memory complexity of self-attention are quadratic in sequence length. Approximate attention methods have attempted to trade off model quality with compute time, but often do not achieve wall-clock speedup. We propose FlashAttention, an IO-aware exact attention algorithm that uses tiling to reduce the number of memory reads/writes between GPU high bandwidth memory (HBM) and GPU on-chip SRAM.",
        url="https://arxiv.org/abs/2205.14135",
        source="arxiv",
    ),
    ScholarlyPaper(
        paper_id="arxiv:2005.11401",
        title="Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
        authors=["Patrick Lewis", "Ethan Perez", "Aleksandra Piktus", "Fabio Petroni"],
        year=2020,
        abstract="Large pre-trained language models have been shown to store factual knowledge in their parameters, but their ability to access and precisely manipulate knowledge is still limited. We explore general-purpose fine-tuning recipes for retrieval-augmented generation (RAG) — models which combine pre-trained parametric and non-parametric memory for language generation. We introduce RAG models where the parametric memory is a pre-trained seq2seq model and the non-parametric memory is a dense vector index of Wikipedia.",
        url="https://arxiv.org/abs/2005.11401",
        source="arxiv",
    ),
    ScholarlyPaper(
        paper_id="arxiv:2310.11511",
        title="Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection",
        authors=["Akari Asai", "Zeqiu Wu", "Yizhong Wang", "Avirup Sil", "Hannaneh Hajishirzi"],
        year=2023,
        abstract="Despite their remarkable capabilities, large language models (LLMs) often generate responses containing factual errors due to relying solely on their parametric knowledge. We propose Self-Reflective Retrieval-Augmented Generation (Self-RAG) that improves an LLM's quality and factuality through retrieval and self-reflection tokens. Our framework trains a single arbitrary LM that adaptively retrieves passages on-demand, generates responses, and reflects on retrieved passages and its own generations.",
        url="https://arxiv.org/abs/2310.11511",
        source="arxiv",
    ),
]


def _filter_mock_papers(query: str, max_results: int) -> List[ScholarlyPaper]:
    """Filter mock papers by query keywords or return defaults."""
    q_tokens = set(re.findall(r"\w+", query.lower()))
    scored: List[tuple[int, ScholarlyPaper]] = []
    for p in OFFLINE_FIXTURE_PAPERS:
        text = f"{p.title} {p.abstract}".lower()
        score = sum(1 for t in q_tokens if t in text)
        scored.append((score, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    results = [p for _, p in scored[:max_results]]
    return results or OFFLINE_FIXTURE_PAPERS[:max_results]


def parse_arxiv_atom(xml_text: str) -> List[ScholarlyPaper]:
    """Parse arXiv Atom XML response into ScholarlyPaper list."""
    papers: List[ScholarlyPaper] = []
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return papers

    atom_ns = "{http://www.w3.org/2005/Atom}"
    for entry in root.findall(f"{atom_ns}entry"):
        id_elem = entry.find(f"{atom_ns}id")
        title_elem = entry.find(f"{atom_ns}title")
        summary_elem = entry.find(f"{atom_ns}summary")
        published_elem = entry.find(f"{atom_ns}published")

        if title_elem is None or summary_elem is None:
            continue

        raw_id = id_elem.text.strip() if id_elem is not None and id_elem.text else ""
        arxiv_num = raw_id.split("/abs/")[-1].strip() if "/abs/" in raw_id else raw_id
        if not _ARXIV_ID.fullmatch(arxiv_num):
            continue  # Includes arXiv API error entries, which are not papers.
        paper_id = f"arxiv:{arxiv_num}" if not arxiv_num.startswith("arxiv:") else arxiv_num

        title = " ".join(title_elem.text.split()) if title_elem.text else ""
        abstract = " ".join(summary_elem.text.split()) if summary_elem.text else ""
        if not title.strip() or not abstract.strip():
            continue

        authors: List[str] = []
        for author in entry.findall(f"{atom_ns}author"):
            name_elem = author.find(f"{atom_ns}name")
            if name_elem is not None and name_elem.text:
                authors.append(name_elem.text.strip())

        year = None
        if published_elem is not None and published_elem.text:
            try:
                year = int(published_elem.text[:4])
            except ValueError:
                year = None

        url = f"https://arxiv.org/abs/{arxiv_num}" if arxiv_num else raw_id

        papers.append(
            ScholarlyPaper(
                paper_id=paper_id,
                title=title,
                authors=authors,
                year=year,
                abstract=abstract,
                url=url,
                source="arxiv",
            )
        )
    return papers


def parse_semantic_scholar(data: Any) -> List[ScholarlyPaper]:
    """Keep usable API records when another result is incomplete or malformed.

    Canonical links are constructed only from validated provider identifiers;
    an invalid optional arXiv identifier must not become a fabricated arXiv URL.
    """
    records = data.get('data') if isinstance(data, dict) else None
    papers = []
    if not isinstance(records, list):
        return papers
    for item in records:
        if not isinstance(item, dict):
            continue
        title, abstract, source_id = (item.get(key) for key in ('title','abstract','paperId'))
        if (not isinstance(title,str) or not title.strip() or not isinstance(abstract,str) or not abstract.strip()
                or not isinstance(source_id,str) or not re.fullmatch(r'[a-fA-F0-9]{40}',source_id)):
            continue
        external_ids = item.get('externalIds')
        arxiv_id = external_ids.get('ArXiv') if isinstance(external_ids,dict) else None
        arxiv_id = arxiv_id if isinstance(arxiv_id,str) and _ARXIV_ID.fullmatch(arxiv_id) else None
        authors = item.get('authors')
        authors = [author['name'].strip() for author in authors if isinstance(author,dict)
            and isinstance(author.get('name'),str) and author['name'].strip()] if isinstance(authors,list) else []
        year = item.get('year')
        papers.append(ScholarlyPaper(paper_id=f'arxiv:{arxiv_id}' if arxiv_id else f'ss:{source_id}',
            title=title.strip(),authors=authors,year=year if type(year) is int else None,abstract=abstract.strip(),
            url=f'https://arxiv.org/abs/{arxiv_id}' if arxiv_id else f'https://www.semanticscholar.org/paper/{source_id}',
            source='semanticscholar'))
    return papers


async def search_external_scholarly(
    query: str,
    max_results: int = 3,
    timeout_seconds: float = 6.0,
    force_mock: Optional[bool] = None,
    *,
    title_only: bool = False,
) -> List[ScholarlyPaper]:
    """Search external scholarly literature via arXiv or Semantic Scholar APIs.

    Mock data is never cached or used as a live fallback. Empty live results
    mean the agent must disclose the missing external evidence.
    """
    bounded_limit = max(1, min(int(max_results), 6))
    clean_query = query.strip()
    if not clean_query:
        return []

    is_mock = get_settings().mock_providers if force_mock is None else force_mock
    if is_mock:
        return _filter_mock_papers(clean_query, bounded_limit)

    cache_key = f"{clean_query.lower()}:{bounded_limit}:{title_only}"
    cached = _SCHOLARLY_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < 900:
        return cached[1]

    # One budget covers API, official HTML and secondary-provider fallbacks.
    # Per-provider timeouts multiplied latency and left no time for synthesis.
    deadline = time.monotonic() + max(.001, timeout_seconds)
    def remaining():
        return max(.001, deadline - time.monotonic())
    loop = asyncio.get_running_loop()
    # Live arXiv query
    try:
        # Escape query syntax and make each keyword's field explicit.
        terms = re.findall(r"\w+(?:-\w+)*", clean_query)[:16]
        if not terms:
            return []
        params = {"search_query": ('ti:"'+' '.join(terms)+'"') if title_only else " AND ".join(f'all:{term}' for term in terms),
                  "start": 0, "max_results": bounded_limit, "sortBy": "relevance"}
        from backend.app.catalog import fetch_document
        queries = [params['search_query']]
        if len(terms) > 3 and not title_only:
            queries.append(' AND '.join(f'all:{term}' for term in terms[:3]))
        if _ARXIV_API_BACKOFF.get(loop, 0) > time.monotonic():
            queries = []
        for search_query in queries:
            doc = await asyncio.wait_for(fetch_document('https://export.arxiv.org/api/query',
                {**params, 'search_query':search_query}), min(remaining(), timeout_seconds / 3))
            papers = parse_arxiv_atom(doc.body)
            if papers:
                return _cache_results(cache_key,papers[:bounded_limit])
    except Exception as error:
        already_backing_off = _ARXIV_API_BACKOFF.get(loop, 0) > time.monotonic()
        if isinstance(error, (TimeoutError, httpx.TimeoutException)):
            # Cancellation by the caller still propagates. Only an exhausted
            # API sub-budget opens this short process-local circuit.
            _ARXIV_API_BACKOFF[loop] = time.monotonic() + 60
        import logging
        log = logging.getLogger(__name__)
        (log.debug if already_backing_off else log.warning)(
            'arXiv scholarly search failed; trying alternate sources: %s: %s', type(error).__name__, error)

    # The official search remains usable when the export API is unavailable.
    # Reuse its existing parser, pacing and document cache rather than dropping
    # the entire arXiv discovery branch on an API-only outage.
    try:
        from backend.app.catalog import fetch_document
        doc = await asyncio.wait_for(fetch_document('https://arxiv.org/search/', {
            'query':clean_query, 'searchtype':'title' if title_only else 'all',
            'abstracts':'show', 'order':'', 'size':50}), min(remaining(), timeout_seconds / 3))
        papers = parse_arxiv_search(doc.body)
        if papers:
            if not title_only:
                from backend.app.retrieval.bm25 import LuceneBM25, tokenize_text
                corpus = [tokenize_text(p.title+' '+p.title+' '+p.abstract) for p in papers]
                scores = LuceneBM25(corpus).get_scores(tokenize_text(clean_query))
                papers = [papers[i] for i in sorted(range(len(papers)),key=lambda i:scores[i],reverse=True) if scores[i]>0]
            return _cache_results(cache_key, papers[:bounded_limit])
    except Exception:
        pass

    # Secondary fallback: Semantic Scholar API
    try:
        ss_url = "https://api.semanticscholar.org/graph/v1/paper/search"
        params = {
            "query": clean_query,
            "limit": bounded_limit,
            "fields": "title,authors,abstract,year,url,externalIds",
        }
        async with httpx.AsyncClient(timeout=remaining(), follow_redirects=True) as client:
            resp = await asyncio.wait_for(client.get(ss_url, params=params), remaining())
            if resp.status_code == 200:
                ss_papers = parse_semantic_scholar(resp.json())
                if ss_papers:
                    return _cache_results(cache_key, ss_papers[:bounded_limit])
    except Exception:
        pass

    return []


_TOPIC_STOPWORDS = frozenset({
    'paper', 'papers', 'study', 'studies', 'primary', 'method', 'methods', 'model', 'models',
    'approach', 'approaches', 'technique', 'techniques', 'compare', 'contrast', 'versus',
    'research', 'direction', 'directions', 'future', 'novel', 'efficient', 'review', 'literature',
    'analysis', 'evaluation', 'evidence', 'establish', 'needed', 'missing', 'other', 'using',
    # Task phrasing is not domain confirmation for an ambiguous method name.
    'from', 'when', 'which', 'with', 'that', 'this', 'these', 'those', 'their', 'they',
    'have', 'will', 'does', 'would', 'could', 'should', 'into', 'about', 'before', 'after',
    'than', 'then', 'both', 'each', 'such', 'most', 'more', 'some', 'only', 'also', 'well',
    'between', 'whether', 'source', 'sources', 'relevant', 'detail', 'details', 'cost', 'costs',
    'time', 'need', 'needs', 'question', 'questions', 'answer', 'answers', 'report', 'reports',
    'reported', 'find', 'search', 'finding', 'based',
})


def _decode_openalex_abstract(inverted_index: Any) -> str:
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    positions: List[Tuple[int, str]] = []
    for word, idxs in inverted_index.items():
        if not isinstance(word, str) or not isinstance(idxs, list):
            continue
        for pos in idxs:
            if isinstance(pos, int) and pos >= 0:
                positions.append((pos, word))
    if not positions:
        return ""
    positions.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in positions)


def parse_openalex_works(data: Any) -> List[Tuple[ScholarlyPaper, int]]:
    """Parse OpenAlex works JSON into (ScholarlyPaper, cited_by_count) pairs."""
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return []
    parsed: List[Tuple[ScholarlyPaper, int]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        title = " ".join((item.get("title") or "").split())
        abstract = " ".join(_decode_openalex_abstract(item.get("abstract_inverted_index")).split())
        if not title or not abstract:
            continue
        ids = item.get("ids") if isinstance(item.get("ids"), dict) else {}
        arxiv_id: Optional[str] = None
        doi_raw = ids.get("doi") or item.get("doi") or ""
        if isinstance(doi_raw, str):
            m_doi_arxiv = re.search(r"10\.48550/arxiv\.(" + _ARXIV_ID.pattern + r")", doi_raw, re.I)
            if m_doi_arxiv:
                arxiv_id = m_doi_arxiv.group(1)
        if not arxiv_id:
            for loc in (item.get("locations") or []):
                if not isinstance(loc, dict):
                    continue
                for url_field in (loc.get("landing_page_url"), loc.get("pdf_url")):
                    if isinstance(url_field, str):
                        m = re.search(r"arxiv\.org/(?:abs|pdf|html)/(" + _ARXIV_ID.pattern + r")", url_field, re.I)
                        if m:
                            arxiv_id = m.group(1)
                            break
                if arxiv_id:
                    break
        doi_clean = ""
        if isinstance(doi_raw, str) and doi_raw:
            doi_clean = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi_raw.strip(), flags=re.I)
        openalex_id = (item.get("id") or "").rsplit("/", 1)[-1]
        if arxiv_id:
            paper_id = f"arxiv:{arxiv_id}"
            url = f"https://arxiv.org/abs/{arxiv_id}"
        elif doi_clean:
            paper_id = f"doi:{doi_clean.lower()}"
            url = f"https://doi.org/{doi_clean}"
        elif openalex_id:
            paper_id = f"openalex:{openalex_id}"
            url = f"https://openalex.org/{openalex_id}"
        else:
            continue
        authors = []
        for auth in (item.get("authorships") or [])[:8]:
            if isinstance(auth, dict) and isinstance(auth.get("author"), dict):
                name = (auth["author"].get("display_name") or "").strip()
                if name:
                    authors.append(name)
        year = item.get("publication_year")
        citations = int(item.get("cited_by_count") or 0)
        parsed.append((
            ScholarlyPaper(
                paper_id=paper_id,
                title=title,
                authors=authors,
                year=year if isinstance(year, int) else None,
                abstract=abstract,
                url=url,
                source="openalex",
            ),
            citations,
        ))
    return parsed


async def search_openalex_works(
    query: str,
    max_results: int = 5,
    timeout_seconds: float = 6.0,
) -> List[Tuple[ScholarlyPaper, int]]:
    """Query OpenAlex works API with relevance sorting and citation counts."""
    clean_query = " ".join(query.split())
    if not clean_query or get_settings().mock_providers:
        return []
    cache_key = f"oa:{clean_query.lower()}:{max_results}"
    cached = _OPENALEX_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < 900:
        return cached[1]
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True) as client:
            resp = await client.get(
                "https://api.openalex.org/works",
                params={
                    "search": clean_query,
                    "per-page": max(1, min(int(max_results), 10)),
                    "sort": "relevance_score:desc",
                    "select": "id,doi,title,publication_year,cited_by_count,authorships,abstract_inverted_index,ids,locations",
                },
                headers={"User-Agent": "Semagist/0.2 (research assistant)"},
            )
            if resp.status_code != 200:
                return []
            works = parse_openalex_works(resp.json())
            if works:
                if len(_OPENALEX_CACHE) >= 128:
                    _OPENALEX_CACHE.pop(next(iter(_OPENALEX_CACHE)))
                _OPENALEX_CACHE[cache_key] = (time.monotonic(), works)  # type: ignore[assignment]
            return works
    except Exception:
        return []


async def search_openalex(
    query: str,
    max_results: int = 5,
    timeout_seconds: float = 6.0,
) -> List[ScholarlyPaper]:
    works = await search_openalex_works(query, max_results=max_results, timeout_seconds=timeout_seconds)
    return [paper for paper, _ in works[:max_results]]


def _compact_alnum(text: str) -> str:
    return "".join(re.findall(r"[a-z0-9]+", text.casefold()))


async def resolve_primary_paper(
    target: str,
    context_query: str = "",
    timeout_seconds: float = 6.0,
) -> Optional[ScholarlyPaper]:
    """Resolve a paper title, short model/method name, or arXiv/DOI ID to its primary study."""
    clean_target = target.strip()
    if not clean_target:
        return None
    has_explicit_id = bool(
        re.search(r"(?<![\w.])" + _ARXIV_ID.pattern + r"(?![\w.])", re.sub(r"10\.48550/arxiv\.", "", clean_target, flags=re.I))
        or re.search(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", clean_target, re.I)
    )
    if has_explicit_id or get_settings().mock_providers:
        return await lookup_scholarly_paper(clean_target)

    topic_words = [
        w for w in re.findall(r"[a-zA-Z]{4,}", context_query.lower())
        if w not in _TOPIC_STOPWORDS
    ]
    # An acronym cannot corroborate its own topical relevance (e.g. FLARE
    # resolves to a highly cited solar-flare paper when the question is RAG).
    target_words = set(re.findall(r'[a-zA-Z]{4,}', clean_target.lower()))
    topic_words = [w for w in topic_words if w not in target_words]
    topic_set = set(topic_words)
    queries = [clean_target]
    if len(clean_target.split()) <= 2 and topic_words:
        queries.append(f"{clean_target} {' '.join(dict.fromkeys(topic_words[:3]))}")

    batches = await asyncio.gather(
        *(search_openalex_works(q, max_results=6, timeout_seconds=timeout_seconds) for q in queries),
        return_exceptions=True,
    )
    target_compact = _compact_alnum(clean_target)
    target_stem = target_compact[:-1] if len(target_compact) > 5 and target_compact.endswith("s") else target_compact
    best_paper: Optional[ScholarlyPaper] = None
    best_score = -1.0
    seen_ids: set[str] = set()
    for batch in batches:
        if isinstance(batch, BaseException):
            continue
        for paper, citations in batch:
            key = re.sub(r"v\d+$", "", paper.paper_id)
            if key in seen_ids:
                continue
            seen_ids.add(key)
            title_compact = _compact_alnum(paper.title)
            abstract_compact = _compact_alnum(paper.abstract)
            in_title = bool(target_stem and (target_stem in title_compact or title_matches(clean_target, paper.title)))
            in_abstract = bool(target_stem and target_stem in abstract_compact)
            if not (in_title or in_abstract):
                continue
            content_tokens = set(re.findall(r"[a-z]{4,}", f"{paper.title} {paper.abstract}".lower()))
            overlap = len(topic_set & content_tokens)
            if topic_set and overlap == 0:
                continue
            score = 0.0
            if title_matches(clean_target, paper.title):
                score += 4.0
            elif in_title:
                score += 2.6
            else:
                score += 1.0
            score += 0.7 * min(4, overlap)
            score += 0.45 * math.log1p(max(0, citations))
            if paper.paper_id.startswith("arxiv:"):
                score += 0.6
            if score > best_score:
                best_score = score
                best_paper = paper
    if best_paper is not None:
        return best_paper
    # Avoid slow arXiv title scraping for short generic phrases when OpenAlex already ran cleanly.
    if any(not isinstance(b, BaseException) for b in batches) and len(clean_target.split()) <= 3:
        return None
    return await lookup_scholarly_paper(clean_target)
