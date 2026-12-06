"""Expose the QASPER retrieval and agent evaluation CLI.

Run python -m research.evaluation.run_eval from the repository root with
an explicit configuration, split, B1–B4 or A1/A2 pipeline, and live or
replay mode.

Load each paper into memory and call the shared chunking, retrieval, and
agent code directly. Supply adapters for the selected mode. Use the shared single-model controller for B0/B1/B2/P1 QA. Historical A1/A2
and retrieval namespaces retain their original meaning.

Write the manifest, per-query results, errors, usage, and metric tables
with enough information to reproduce the run.
"""

from typing import Any, Dict, List, Optional
import argparse
import asyncio
import json
import os
import subprocess
import time
import uuid
import yaml

from backend.app.core.schemas import ParagraphInput, SourceLocation, PaperIngestRequest, SectionInput
from backend.app.retrieval.chunking import chunk_paper
from backend.app.retrieval.bm25 import BM25Index
from backend.app.retrieval.hybrid import retrieve_hybrid
from backend.app.cache.paper_store import store_paper_and_chunks
from backend.app.agent.self_healing import run_answering
from backend.app.agent.model_router import ModelRouter, RoutingMode
from backend.app.providers.client import RetrievalClient, LLMClient
from research.datasets.qasper import (
    QasperSample,
    QasperAnnotation,
    map_evidence_to_paragraphs,
    classify_query_eligibility,
)
from research.evaluation.metrics import (
    compute_retrieval_metrics,
)
from research.evaluation.replay import ReplayAdapter, ReplayError
from research.evaluation.qa_audit import run_qa_audit


def get_git_revision() -> Dict[str, str]:
    """Retrieve current commit hash and dirty status for artifact manifest."""
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL
        ).decode("utf-8").strip()
    except Exception:
        commit = "unknown"

    try:
        status_out = subprocess.check_output(
            ["git", "status", "--porcelain"], stderr=subprocess.DEVNULL
        ).decode("utf-8").strip()
        is_dirty = len(status_out) > 0
    except Exception:
        is_dirty = False

    return {"commit": commit, "dirty": str(is_dirty)}


def _evaluate_dataset(
    papers_data: List[Dict[str, Any]],
    pipeline: str = "B1",
    mode: str = "replay",
    config: Optional[Dict[str, Any]] = None,
    output_dir: Optional[str] = None,
    replay_adapter: Optional[ReplayAdapter] = None,
) -> Dict[str, Any]:
    """Evaluate retrieval or QA pipeline across papers and write immutable artifacts."""
    run_id = f"eval_{pipeline.lower()}_{int(time.time())}_{str(uuid.uuid4())[:6]}"
    if not output_dir:
        output_dir = os.path.join("artifacts", run_id)
    os.makedirs(output_dir, exist_ok=True)

    results: List[Dict[str, Any]] = []
    eligible_metrics: List[Dict[str, float]] = []

    for paper in papers_data:
        paper_id = paper.get("paper_id", "unknown_paper")
        raw_paragraphs = paper.get("paragraphs", [])

        # Format paragraphs for chunking and mapping
        formatted_paragraphs = []
        for i, p in enumerate(raw_paragraphs):
            loc_data = p.get("locator", {"element_id": p.get("id", f"p{i}")})
            loc = SourceLocation(**loc_data) if isinstance(loc_data, dict) else SourceLocation()
            formatted_paragraphs.append(
                ParagraphInput(
                    id=p.get("id", f"p{i}"),
                    section_id=p.get("section_id", "s0"),
                    section_path=p.get("section_path", "Main"),
                    order=i,
                    text=p.get("text", ""),
                    locator=loc,
                )
            )

        chunks = chunk_paper(formatted_paragraphs, max_tokens=400, paper_id=paper_id)

        # Ingest paper into store for real product pipeline execution
        paper_req = PaperIngestRequest(
            arxiv_id=paper_id,
            version="v1",
            canonical_url=f"https://arxiv.org/abs/{paper_id}",
            title=paper.get("title", "Paper"),
            sections=[
                SectionInput(id=p.section_id, heading=p.section_path, path=p.section_path, order=idx)
                for idx, p in enumerate(formatted_paragraphs)
            ],
            paragraphs=formatted_paragraphs,
        )
        store_paper_and_chunks(
            paper_id=paper_id,
            owner_id="eval-user",
            paper_req=paper_req,
            content_hash=f"eval_hash_{paper_id}",
            chunks=chunks,
            lexical_ready=True,
            semantic_ready=True,
        )

        bm25 = BM25Index(chunks)
        retrieval_client = RetrievalClient()
        passage_vectors: Dict[str, List[float]] = {}
        if mode != "replay" and pipeline in ("B2", "B3", "B4"):
            vec_list = asyncio.run(retrieval_client.get_embeddings([c.text for c in chunks], prefix="passage: ", mock=(mode == "fixture")))
            passage_vectors = {c.passage_id: v for c, v in zip(chunks, vec_list)}

        for q_dict in paper.get("questions", []):
            q_id = q_dict.get("question_id", str(uuid.uuid4()))
            q_text = q_dict.get("question", "")
            annotations = [
                QasperAnnotation(
                    answer=a.get("answer", ""),
                    evidence=a.get("evidence", []),
                    unanswerable=a.get("unanswerable", False),
                )
                for a in q_dict.get("annotations", [])
            ]

            sample = QasperSample(
                question_id=q_id,
                paper_id=paper_id,
                question=q_text,
                annotations=annotations,
            )
            sample = map_evidence_to_paragraphs(sample, formatted_paragraphs)
            eligibility = classify_query_eligibility(sample)

            predicted_parents: List[str] = []
            candidate_passage_ids: List[str] = []
            answer_text = ""
            answer_blocks = []
            emitted_citations = []
            available_evidence_ids = []
            status = "completed"

            if mode == "replay" and replay_adapter:
                rec = replay_adapter.get_record(q_id)
                predicted_parents = rec.get("predicted_parents", [])
                candidate_passage_ids = rec.get("candidate_passage_ids", predicted_parents)
                answer_text = rec.get("answer_text", "")
                answer_blocks = rec.get("answer_blocks", [])
                emitted_citations = rec.get("emitted_citation_ids", rec.get("citations", []))
                available_evidence_ids = rec.get("available_evidence_ids", predicted_parents)
                status = rec.get("status", "unknown")
            else:
                # Live or Fixture execution via real product pipelines
                if pipeline in ("B1", "B2", "B3", "B4"):
                    ev_res = asyncio.run(
                        retrieve_hybrid(
                            query=q_text,
                            chunks=chunks,
                            bm25_index=bm25,
                            mode=pipeline,
                            top_k=5,
                            paper_id=paper_id,
                            owner_id="eval-user",
                            retrieval_client=retrieval_client,
                            passage_vectors=passage_vectors,
                        )
                    )
                    predicted_parents = [ev.passage_id for ev in ev_res.evidence]
                    candidate_passage_ids = ev_res.candidate_passage_ids
                elif pipeline in ("A1", "A2"):
                    router = ModelRouter(mode=RoutingMode.SINGLE_MODEL)
                    agent_res = asyncio.run(
                        run_answering(
                            run_id=q_id,
                            paper_id=paper_id,
                            owner_id="eval-user",
                            question=q_text,
                            method_id="B1" if pipeline == "A1" else "P1",
                            router=router,
                            gateway=LLMClient(mock=(mode == "fixture")),
                        )
                    )
                    predicted_parents = [ev.passage_id for ev in agent_res.evidence]
                    candidate_passage_ids = predicted_parents
                    answer_blocks = [b.model_dump() for b in agent_res.answer_blocks]
                    answer_text = " ".join(b.text for b in agent_res.answer_blocks)
                    emitted_citations = agent_res.emitted_citation_ids
                    available_evidence_ids = [ev.passage_id for ev in agent_res.evidence]
                    status = agent_res.status.value

            # Metric evaluation
            query_metrics = {}
            if eligibility["is_text_retrieval_eligible"] and sample.reference_sets:
                query_metrics = compute_retrieval_metrics(
                    predicted_parents=predicted_parents,
                    valid_reference_sets=sample.reference_sets,
                    k=5,
                    candidate_predictions=candidate_passage_ids,
                )
                eligible_metrics.append(query_metrics)

            results.append({
                "question_id": q_id,
                "paper_id": paper_id,
                "question": q_text,
                "pipeline": pipeline,
                "is_unanswerable_gold": eligibility["is_abstention_negative"],
                "gold_reference_sets": sample.reference_sets,
                "predicted_parents": predicted_parents,
                "metrics": query_metrics,
                "answer_text": answer_text,
                "answer_blocks": answer_blocks,
                "emitted_citation_ids": emitted_citations,
                "available_evidence_ids": available_evidence_ids,
                "status": status,
            })

    # Aggregate metrics
    mean_metrics: Dict[str, float] = {
        "recall@5": 0.0,
        "f1@5": 0.0,
        "candidate_recall@20": 0.0,
        "mrr@10": 0.0,
    }
    if eligible_metrics:
        for k in mean_metrics.keys():
            scores = [m[k] for m in eligible_metrics if k in m]
            if scores:
                mean_metrics[k] = sum(scores) / len(scores)

    mean_metrics["eligible_queries_count"] = float(len(eligible_metrics))
    mean_metrics["total_queries_count"] = float(len(results))

    # Add QA audit summary for QA pipelines
    if pipeline in ("A1", "A2"):
        audit_summary = run_qa_audit(results)
        mean_metrics.update(audit_summary)

    # Save immutable artifacts
    git_info = get_git_revision()
    manifest_data = {
        "run_id": run_id,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pipeline": pipeline,
        "mode": mode,
        "git_commit": git_info["commit"],
        "git_dirty": git_info["dirty"],
        "config": config or {},
        "total_queries": len(results),
        "eligible_queries": len(eligible_metrics),
    }

    with open(os.path.join(output_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2)

    with open(os.path.join(output_dir, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    with open(os.path.join(output_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(mean_metrics, f, indent=2)

    return mean_metrics


def evaluate_dataset(papers_data, pipeline="B1", mode="replay", config=None, output_dir=None, replay_adapter=None):
    """Every evaluation uses a disposable database and explicit provider mode."""
    import tempfile
    from backend.app.core.config import get_settings
    from backend.app.core.db import _local
    from backend.app.cache import paper_store
    if mode not in {"fixture", "replay", "live"}:
        raise ValueError("Unknown evaluation mode")
    if mode == "replay" and replay_adapter is None:
        raise ReplayError("Replay requires recorded outputs; live fallback is forbidden")
    from backend.app.core.config import settings_context
    settings = get_settings().model_copy(deep=True)
    caches=[paper_store._chunks_cache,paper_store._bm25_cache,paper_store._vectors_cache]
    saved=[dict(cache) for cache in caches]
    with tempfile.TemporaryDirectory(prefix="semagist-eval-") as root:
        settings.db_path = os.path.join(root, "eval.db")
        settings.mock_providers = mode != "live"
        for cache in caches: cache.clear()
        try:
            with settings_context(settings):
                return _evaluate_dataset(papers_data, pipeline, mode, config, output_dir, replay_adapter)
        finally:
            conn = getattr(_local, "connections", {}).pop(settings.db_path, None)
            if conn: conn.close()
            for cache,contents in zip(caches,saved): cache.clear();cache.update(contents)



def qa_run_identity(settings, papers, subset, split, mode, method, retrieval_mode, source_checksum, replay_checksum=None):
    from pathlib import Path
    from backend.app.retrieval.context import digest
    from backend.app.agent.prompts import ANSWERING_PROMPT_VERSION
    from research.evaluation.metrics import QASPER_SCORER_SHA256
    # Include untracked implementation too; exclude local reports/artifacts/data.
    sources={}
    for root in ('backend','research','extension/src','configs','scripts'):
        for path in sorted(Path(root).rglob('*')):
            if path.is_file() and path.suffix in {'.py','.ts','.tsx','.yaml','.json','.html'} and '__pycache__' not in path.parts:
                sources[str(path)]=__import__('hashlib').sha256(path.read_bytes()).hexdigest()
    from urllib.parse import urlsplit,urlunsplit
    def endpoint(value):
        parts=urlsplit(value)
        return urlunsplit((parts.scheme,parts.netloc.split('@')[-1],parts.path,'',''))
    effective={k:getattr(settings,k).model_dump(mode='json') for k in ('models','answering','limits','retrieval')}
    config_hash=digest(effective)
    identity=dict(code_hash=digest(sources),effective_config=effective,config_hash=config_hash,prompt_version=ANSWERING_PROMPT_VERSION,
        schema_version='1',official_scorer_sha256=QASPER_SCORER_SHA256,policy_version='one-round-1',dataset_sha256=source_checksum,subset_sha256=digest(subset),split=split,
        mode=mode,method_id=method,retrieval_mode=retrieval_mode,seed=subset.get("seed",42),replay_sha256=replay_checksum,
        gateway=endpoint(settings.api_url.rstrip('/').removesuffix('/v1')+'/v1/chat/completions'),retrieval_endpoint=endpoint(settings.api_url),
        embedding_endpoint=endpoint(RetrievalClient(settings=settings).embedding_url),
        rerank_endpoint=endpoint(RetrievalClient(settings=settings).rerank_url),
        cache_policy='one_corpus_index_per_paper_per_run; no_shared_drafts',model_identity='requested_alias; weights_not_verified')
    return dict(identity_hash=digest(identity),**identity)


def evaluate_answering(papers, *, method='P1', retrieval_mode='B4', mode='fixture', config=None,
                       output_dir, split='dev', source_checksum=None, subset=None, resume=False, replay_dir=None, provider_preflight=None):
    """Offline fixtures/live/pipeline replay all execute the shared product core."""
    import tempfile,hashlib,csv,fcntl
    from pathlib import Path
    from backend.app.core.config import Settings,settings_context
    from backend.app.core.db import init_db,_local
    from backend.app.providers.client import LLMClient
    from backend.app.agent.self_healing import run_answering
    from backend.app.agent.schemas import DraftAnswer,VerificationReport
    from backend.app.agent.verification import validate_report,release_supported
    from backend.app.retrieval.context import digest,full_paper_view
    from backend.app.agent.model_router import estimate_input_tokens
    from backend.app.agent.prompts import DRAFT_PROMPT, build_stage_messages
    from backend.app.cache import paper_store
    from research.evaluation.replay import PipelineReplay
    from research.evaluation.metrics import answer_f1,summarize_answering
    if mode not in {'fixture','live','replay'}: raise ValueError('Unknown evaluation mode')
    if method not in {'B0','B1','B2','P1'}: raise ValueError('Unknown answering method')
    settings=Settings(**(config or {}))
    if mode=='live' and not settings.api_key:
        raise ValueError('Live provider preflight requires the configured API_KEY credential')
    if mode=='live':
        expected=qa_run_identity(settings,[],{},split,mode,method,retrieval_mode,'preflight')
        if not provider_preflight or provider_preflight.get('mode')!='live' or provider_preflight.get('passed') is not True:
            raise ValueError('Live evaluation requires a successful bounded --provider-preflight artifact')
        for key in ('config_hash','gateway','embedding_endpoint','rerank_endpoint','prompt_version','schema_version'):
            if provider_preflight.get(key)!=expected[key]: raise ValueError('Provider preflight identity mismatch: '+key)
        required={'draft0','audit0','embedding','rerank'}
        successful={r['operation'] for r in provider_preflight.get('operations',[]) if r.get('status')=='success'}
        if not required<=successful: raise ValueError('Provider preflight is missing successful typed/retrieval contracts')
    # Native provider adapters receive explicit mode, independently of environment defaults.
    settings.mock_providers=mode!='live'
    source_checksum=source_checksum or digest(papers)
    subset=subset or dict(question_ids=[q['question_id'] for p in papers for q in p['questions']])
    replay_manifest=None;replay_traces=[];replay_checksum=None
    if mode=='replay':
        if not replay_dir: raise ReplayError('Pipeline replay requires --replay-dir; score replay is a separate legacy operation')
        replay_dir=Path(replay_dir)
        replay_manifest=json.loads((replay_dir/'manifest.json').read_text())
        for p in sorted((replay_dir/'traces').glob('*.json')):
            content=p.read_bytes()
            if replay_manifest.get('trace_checksums',{}).get(p.name)!=hashlib.sha256(content).hexdigest():
                raise ReplayError('Missing/corrupt pipeline trace checksum')
            replay_traces.append(json.loads(content))
        replay_checksum=digest(replay_manifest)
    manifest=qa_run_identity(settings,papers,subset,split,mode,method,retrieval_mode,source_checksum,replay_checksum)
    if replay_manifest:
        for key in ('config_hash','dataset_sha256','subset_sha256','method_id','retrieval_mode'):
            if replay_manifest[key]!=manifest[key]: raise ReplayError('Replay identity mismatch: '+key)
    out=Path(output_dir)
    out.mkdir(parents=True,exist_ok=True)
    with (out/'.run-lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        existing=out/'manifest.json'
        if existing.exists():
            previous=json.loads(existing.read_text())
            if not resume or previous['identity_hash']!=manifest['identity_hash']:
                raise ValueError('Output directory already has a different run, or --resume was not supplied')
            manifest=previous
        elif any(p.name!='.run-lock' for p in out.iterdir()):
            raise ValueError('Refusing to overwrite a nonempty output directory')
        if (out/'inflight.json').exists() or (out/'interrupted.json').exists():
            raise ValueError('Interrupted execution has unresolved usage/counters; audit its preserved artifacts before starting a distinct run')
        manifest.setdefault('trace_checksums',{})
        manifest.setdefault('indexing',[])
        manifest['git']=get_git_revision()
        (out/'traces').mkdir(exist_ok=True)
        def save_manifest():
            temp=out/'manifest.json.tmp';temp.write_text(json.dumps(manifest,indent=2));temp.replace(existing)
        save_manifest()
        rows=[]
        result_path=out/'results.jsonl'
        if result_path.exists():
            for line in result_path.read_text().splitlines():
                try: row=json.loads(line)
                except ValueError as error: raise ValueError('Incomplete result ledger; preserve and audit before resume') from error
                if row.get('identity_hash')!=manifest['identity_hash'] or row['question_id'] in {r['question_id'] for r in rows}:
                    raise ValueError('Mixed/duplicate result ledger identity')
                trace_path=out/'traces'/row['trace_file']
                if hashlib.sha256(trace_path.read_bytes()).hexdigest()!=manifest['trace_checksums'].get(trace_path.name):
                    raise ValueError('Resume trace is missing or corrupt')
                rows.append(row)
        done={r['question_id'] for r in rows}
        # Common B0 eligibility is frozen BEFORE running any method, without gold.
        eligible=set();excluded=[]
        for paper in papers:
            paragraphs=[ParagraphInput(id=p['id'],section_id=p.get('section_id','s'),section_path=p.get('section_path','Main'),
                order=i,text=p['text'],locator=p.get('locator')) for i,p in enumerate(paper['paragraphs'])]
            for q in paper['questions']:
                try:
                    view=full_paper_view(paragraphs,paper_id=paper['paper_id'],owner_id='eval-user',source_version=source_checksum,
                        context_limit=settings.limits.model_context_tokens,output_reserve=settings.answering.draft_max_output_tokens)
                    request=build_stage_messages(DRAFT_PROMPT,dict(question=q['question'],view=view.model_dump(mode='json')))
                    if estimate_input_tokens(request)+settings.answering.draft_max_output_tokens>settings.limits.model_context_tokens:
                        raise ValueError('context_ineligible')
                    eligible.add(q['question_id'])
                except ValueError:
                    excluded.append(dict(question_id=q['question_id'],paper_id=paper['paper_id'],reason='context_ineligible'))
        manifest['common_eligible_question_ids']=sorted(eligible);manifest['excluded']=excluded
        save_manifest()
        caches=[paper_store._chunks_cache,paper_store._bm25_cache,paper_store._vectors_cache]
        saved=[dict(cache) for cache in caches]
        for cache in caches: cache.clear()
        try:
            with tempfile.TemporaryDirectory(prefix='semagist-qa-eval-') as temp:
                settings.db_path=str(Path(temp)/'eval.db')
                with settings_context(settings):
                    init_db()
                    retrieval_client=RetrievalClient(settings=settings,mock=mode=='fixture')
                    replay=PipelineReplay(replay_traces,manifest['config_hash'],replay_manifest['config_hash']) if replay_manifest else None
                    for paper in papers:
                        if all(q['question_id'] in done or q['question_id'] not in eligible for q in paper['questions']): continue
                        pid=paper['paper_id']
                        paragraphs=[ParagraphInput(id=p['id'],section_id=p.get('section_id','s'),section_path=p.get('section_path','Main'),
                            order=i,text=p['text'],locator=p.get('locator')) for i,p in enumerate(paper['paragraphs'])]
                        chunks=chunk_paper(paragraphs,max_tokens=settings.retrieval.max_passage_tokens,paper_id=pid)
                        index=BM25Index(chunks);vectors=None;index_start=time.monotonic()
                        index_operation_start=len(retrieval_client.operations)
                        indexing_marker=out/'inflight.json'
                        indexing_marker.write_text(json.dumps(dict(paper_id=pid,operation='corpus_index',usage='unresolved_until_terminal')))
                        try:
                            if mode!='replay' and method!='B0':
                                embedded=asyncio.run(retrieval_client.get_embeddings([c.text for c in chunks],prefix='passage: '))
                                vectors={c.passage_id:v for c,v in zip(chunks,embedded)}
                        except BaseException:
                            (out/'interrupted.json').write_text(json.dumps(dict(paper_id=pid,operation='corpus_index',operations=retrieval_client.operations),indent=2))
                            raise
                        indexing_seconds=time.monotonic()-index_start
                        indexing_operations=list(retrieval_client.operations[index_operation_start:])
                        manifest['indexing'].append(dict(paper_id=pid,seconds=indexing_seconds,operations=indexing_operations,mode=mode))
                        save_manifest()
                        indexing_marker.unlink()
                        async def retrieve(**kw):
                            return await retrieve_hybrid(**kw,bm25_index=index,retrieval_client=retrieval_client,passage_vectors=vectors)
                        for q in paper['questions']:
                            if q['question_id'] in done or q['question_id'] not in eligible: continue
                            router=ModelRouter(settings=settings)
                            started=time.monotonic()
                            marker=out/'inflight.json'
                            def progress(event):
                                # Write before an operation; a killed process leaves an explicit
                                # conservative unresolved reservation, never a clean resume.
                                marker.write_text(json.dumps(dict(question_id=q['question_id'],method_id=method,
                                    active_operation=event.get('state'),attempts=[a.model_dump(mode='json') for a in router.attempts],
                                    unresolved_input_reserve=max(0,settings.limits.max_input_tokens-sum(a.input_tokens for a in router.attempts)),
                                    unresolved_output_reserve=max(0,settings.limits.max_output_tokens-sum(a.output_tokens for a in router.attempts))),indent=2))
                            try:
                                result=asyncio.run(run_answering(q['question_id'],pid,'eval-user',q['question'],method_id=method,
                                    settings=settings,router=router,gateway=replay or LLMClient(mock=mode=='fixture'),
                                    chunks=chunks,source_version=source_checksum,full_paragraphs=paragraphs,on_event=progress,
                                    retrieve=replay.retrieve if replay else retrieve,retrieval_mode=retrieval_mode,strict_retrieval=True))
                            except BaseException:
                                (out/'interrupted.json').write_text(json.dumps(dict(question_id=q['question_id'],
                                    attempts=[a.model_dump(mode='json') for a in router.attempts],
                                    trace=router.answering_trace.model_dump(mode='json') if hasattr(router,'answering_trace') else None),indent=2))
                                raise
                            wall=time.monotonic()-started
                            if replay and replay.lookup_error:
                                raise replay.lookup_error
                            trace=result.verification_trace.model_dump(mode='json')
                            trace_file=digest([method,q['question_id']])+'.json'
                            encoded=json.dumps(trace,ensure_ascii=False,indent=2).encode()
                            (out/'traces'/trace_file).write_bytes(encoded)
                            manifest['trace_checksums'][trace_file]=hashlib.sha256(encoded).hexdigest()
                            save_manifest()  # durable trace before ledger terminal marker
                            annotations=[QasperAnnotation.model_validate(a) for a in q['annotations']]
                            sample=map_evidence_to_paragraphs(QasperSample(question_id=q['question_id'],paper_id=pid,question=q['question'],annotations=annotations),paragraphs)
                            summary=result.answering_metadata.model_dump(mode='json')
                            answer='Unanswerable' if summary['answer_outcome']=='abstained' else ' '.join(b.text for b in result.answer_blocks)
                            operational_score=answer_f1(answer,[a.answer for a in annotations]) if result.status.value not in {'failed','cancelled','refused'} else 0.0
                            technical_stop=summary['stop_reason'] in {'retrieval_error','generation_error','verification_error'}
                            degraded=any(r['retrieval_mode']!=retrieval_mode or r.get('fallback_reason') for r in trace['retrievals'])
                            score=0.0 if technical_stop or degraded else operational_score
                            stages=trace['stages'];initial=stages[0]['input']['view'] if stages else None
                            initial_ids=initial['parent_ids'] if initial else []
                            final_ids=[e.passage_id for e in result.evidence]
                            initial_score=None
                            audit0=next((s for s in stages if s['stage']=='audit0'),None)
                            if audit0 and audit0.get('output') and summary['verification_state'] in {'verified','initial_only'}:
                                from backend.app.agent.schemas import EvidenceView
                                d=DraftAnswer.model_validate(audit0['input']['draft']);v=EvidenceView.model_validate(audit0['input']['view'])
                                report=validate_report(VerificationReport.model_validate(audit0['output']),d,v)
                                released=release_supported(d,report,v)
                                initial_answer='Unanswerable' if released[2]=='abstained' else ' '.join(b.text for b in released[1])
                                initial_score=answer_f1(initial_answer,[a.answer for a in annotations])
                            final_audit=next((s for s in reversed(stages) if s['stage'].startswith('audit') and s.get('output')),None) if summary['verification_state']=='verified' else audit0 if summary['verification_state']=='initial_only' else None
                            row=dict(identity_hash=manifest['identity_hash'],question_id=q['question_id'],paper_id=pid,question=q['question'],
                                method_id=method,status=result.status.value,answer_text=answer,answer_blocks=[b.model_dump() for b in result.answer_blocks],
                                answering_metadata=summary,answer_f1=score,operational_answer_f1=operational_score,
                                technical_stop=technical_stop,retrieval_degraded=degraded,initial_answer_f1=initial_score,
                                recovery_comparison=('improved' if score>initial_score else 'worsened' if score<initial_score else 'unchanged') if initial_score is not None else None,
                                emitted_citation_ids=result.emitted_citation_ids,available_evidence_ids=final_ids,
                                evidence=[e.model_dump(mode='json') for e in result.evidence],initial_view_hash=initial['context_hash'] if initial else None,
                                initial_parent_ids=initial_ids,final_parent_ids=final_ids,
                                retrieval_initial=compute_retrieval_metrics(initial_ids,sample.reference_sets,candidate_predictions=trace['retrievals'][0]['candidate_passage_ids'] if trace['retrievals'] else []) if method!='B0' and sample.reference_sets else None,
                                retrieval_final=compute_retrieval_metrics(final_ids,sample.reference_sets) if method!='B0' and sample.reference_sets else None,
                                all_unanswerable=bool(annotations) and all(a.unanswerable for a in annotations),
                                all_answerable=bool(annotations) and all(not a.unanswerable for a in annotations),
                                mapping_audit=[dict(status=a.mapping_status,figure_table=a.figure_table_evidence) for a in sample.annotations],
                                wall_seconds=wall,indexing_seconds=indexing_seconds,indexing_cost='not_metered' if mode=='live' else 'fixture_or_replay',
                                input_tokens=sum(a.input_tokens for a in router.attempts),output_tokens=sum(a.output_tokens for a in router.attempts),
                                physical_calls=len(router.attempts),usage_estimated=router.usage_estimated,trace_file=trace_file,
                                stage_timings={a.stage:a.elapsed_seconds for a in router.attempts},
                                retrieval_rounds=summary['retrieval_rounds'],indexing_operations=indexing_operations,
                                retrieval_operations=[op for r in trace['retrievals'] for op in r.get('provider_operations',[])],
                                internal_verdicts={verdict:sum(c['verdict']==verdict for c in final_audit['output']['claims']) for verdict in ['supported','contradicted','not_enough_evidence']} if final_audit else None,
                                citation_id_validity=sum(eid in final_ids for eid in result.emitted_citation_ids)/len(result.emitted_citation_ids) if result.emitted_citation_ids else None,
                                quote_span_validity=1.0 if summary['verification_state'] in {'verified','initial_only'} and result.answer_blocks else None,
                                best_reference_type=next(('none' if a.unanswerable else 'extractive' if a.extractive_spans else 'boolean' if a.yes_no is not None else 'abstractive') for a in annotations if answer_f1(answer,[a.answer])==max(answer_f1(answer,[r.answer]) for r in annotations)),
                                requested_model=settings.models.generator,returned_models=list(dict.fromkeys(a.returned_model for a in router.attempts)))
                            with result_path.open('a') as ledger:
                                ledger.write(json.dumps(row,ensure_ascii=False)+'\n');ledger.flush();os.fsync(ledger.fileno())
                            rows.append(row);done.add(q['question_id'])
                            marker.unlink(missing_ok=True)
        finally:
            if 'settings' in locals():
                connection=getattr(_local,'connections',{}).pop(settings.db_path,None)
                if connection: connection.close()
            for cache,contents in zip(caches,saved): cache.clear();cache.update(contents)
        metrics=summarize_answering(rows,mode)
        metrics['excluded_questions']=len(excluded)
        (out/'metrics.json').write_text(json.dumps(metrics,indent=2))
        with (out/'comparison.csv').open('w') as f:
            writer=csv.DictWriter(f,fieldnames=['question_id','paper_id','method_id','status','answer_f1','physical_calls','input_tokens','output_tokens'])
            writer.writeheader();writer.writerows({k:r[k] for k in writer.fieldnames} for r in rows)
        from research.evaluation.qa_audit import export_blind_audit
        export_blind_audit(rows,out)
        return metrics


def run_qa_cli(args):
    from pathlib import Path
    from research.datasets.qasper import read_qasper,select_questions
    if not Path(args.config).is_file(): raise ValueError('Missing effective config file')
    config=yaml.safe_load(Path(args.config).read_text()) or {}
    args.output_dir=args.output_dir or "artifacts/self_healing/"+str(uuid.uuid4())
    if args.mode=='fixture' and not args.dataset_file:
        path=Path(__file__).parents[1]/'tests/fixtures/qasper-fixture-dev-v0.3.json'
    else:
        if not args.dataset_file: raise ValueError('Dataset file is required; no sample fallback outside fixture mode')
        path=Path(args.dataset_file)
    manifest=json.loads(Path(args.dataset_manifest).read_text()) if args.dataset_manifest else None
    if args.mode=='live' and (not manifest or not args.subset_manifest):
        raise ValueError('Live QA requires measured dataset and frozen subset manifests')
    papers,checksum=read_qasper(path,args.split,manifest)
    subset=json.loads(Path(args.subset_manifest).read_text()) if args.subset_manifest else None
    if subset and (subset['split']!=args.split or subset['dataset_sha256']!=checksum):
        raise ValueError('Subset split/checksum mismatch')
    papers=select_questions(papers,args.limit,subset.get('seed',42) if subset else 42,subset['question_ids'] if subset else None)
    if subset and set(subset.get('excluded_paper_ids',[])) & {p['paper_id'] for p in papers}:
        raise ValueError('Frozen subset overlaps excluded dev papers')
    subset=subset or dict(split=args.split,dataset_sha256=checksum,seed=42,question_ids=[q['question_id'] for p in papers for q in p['questions']])
    if args.limit: subset={**subset,'question_ids':[q['question_id'] for p in papers for q in p['questions']]}
    result = evaluate_answering(papers,method=args.method or 'P1',retrieval_mode=args.retrieval_mode,mode=args.mode,
        config=config,output_dir=args.output_dir or 'artifacts/self_healing/'+str(uuid.uuid4()),split=args.split,
        source_checksum=checksum,subset=subset,resume=args.resume,replay_dir=args.replay_dir,
        provider_preflight=json.loads(Path(args.provider_preflight).read_text()) if args.provider_preflight else None)
    if args.compare_run:
        from research.evaluation.metrics import compare_answering_runs
        comparison=compare_answering_runs(args.compare_run,args.output_dir)
        (Path(args.output_dir)/'paired_comparison.json').write_text(json.dumps(comparison,indent=2))
        if comparison['quality_regression'] is True:
            raise ValueError('Paired paper-bootstrap Answer F1 quality regression')
        result['paired_comparison']=comparison
    if args.human_judgments:
        from research.evaluation.qa_audit import import_human_judgments,summarize_human_judgments
        output=Path(args.output_dir)
        judgments=import_human_judgments(args.human_judgments,output/'audit_key.json')
        rows=[json.loads(line) for line in (output/'results.jsonl').read_text().splitlines()]
        result.update(summarize_human_judgments(rows,judgments))
        (output/'metrics.json').write_text(json.dumps(result,indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description="Run QASPER retrieval and agent evaluation.")
    parser.add_argument("--config", type=str, default="configs/baseline.yaml", help="Path to config YAML")
    parser.add_argument("--split", type=str, default="dev", choices=["dev", "test", "train"])
    parser.add_argument("--pipeline", type=str, default="B1", choices=["B1", "B2", "B3", "B4", "A1", "A2"])
    parser.add_argument("--mode", type=str, default="fixture", choices=["replay", "live", "fixture"])
    parser.add_argument("--replay-file", type=str, default=None, help="Path to replay records JSON")
    parser.add_argument("--output-dir", type=str, default=None, help="Directory to save artifacts")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of evaluation samples")

    parser.add_argument('--task', choices=['qa','retrieval'])
    parser.add_argument('--method', choices=['B0','B1','B2','P1'])
    parser.add_argument('--retrieval-mode', default='B4', choices=['B1','B2','B3','B4'])
    parser.add_argument('--dataset-file');parser.add_argument('--dataset-manifest');parser.add_argument('--subset-manifest')
    parser.add_argument('--replay-dir');parser.add_argument('--resume',action='store_true')
    parser.add_argument('--compare-run');parser.add_argument('--human-judgments');parser.add_argument('--provider-preflight')
    args = parser.parse_args()
    if args.task=='retrieval' and args.method:
        raise ValueError('Use --pipeline for retrieval and --method for QA; the namespaces are distinct')
    if args.task=='qa' or args.method:
        print(json.dumps(run_qa_cli(args),indent=2))
        return
    if args.mode=='live':
        raise ValueError('Legacy sample CLI cannot run live. Use --task qa --method and measured dataset manifests.')


    cfg: Dict[str, Any] = {}
    if os.path.exists(args.config):
        with open(args.config, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

    replay_adapter = None
    if args.mode == "replay":
        if not args.replay_file:
            raise ValueError("--replay-file is required when running in replay mode.")
        replay_adapter = ReplayAdapter(args.replay_file)

    # Built-in evaluation sample papers for self-contained execution
    papers_data = [
        {
            "paper_id": "1706.03762",
            "title": "Attention Is All You Need",
            "paragraphs": [
                {"id": "p1", "text": "The dominant sequence transduction models are based on complex recurrent or convolutional neural networks.", "section_path": "1 Introduction"},
                {"id": "p2", "text": "The Transformer is the first transduction model relying entirely on self-attention to compute representations.", "section_path": "1 Introduction"},
                {"id": "p3", "text": "An attention function can be described as mapping a query and a set of key-value pairs to an output.", "section_path": "3.2 Attention"},
                {"id": "p4", "text": "On the WMT 2014 English-to-German translation task, the big transformer model achieves a new state-of-the-art BLEU score of 28.4.", "section_path": "5.1 Machine Translation"},
            ],
            "questions": [
                {
                    "question_id": "q1",
                    "question": "What is the Transformer model based on?",
                    "annotations": [
                        {"answer": "relying entirely on self-attention", "evidence": ["relying entirely on self-attention"], "unanswerable": False}
                    ],
                },
                {
                    "question_id": "q2",
                    "question": "What BLEU score does the transformer achieve on English-to-German translation?",
                    "annotations": [
                        {"answer": "28.4 BLEU", "evidence": ["state-of-the-art BLEU score of 28.4"], "unanswerable": False}
                    ],
                },
                {
                    "question_id": "q3",
                    "question": "What is the learning rate schedule for speech recognition?",
                    "annotations": [
                        {"answer": "Unanswerable", "evidence": [], "unanswerable": True}
                    ],
                },
            ],
        }
    ]

    metrics = evaluate_dataset(
        papers_data=papers_data,
        pipeline=args.pipeline,
        mode=args.mode,
        config=cfg,
        output_dir=args.output_dir,
        replay_adapter=replay_adapter,
    )

    print("=" * 60)
    print(f"Semagist Evaluation Complete: Pipeline={args.pipeline}, Mode={args.mode}")
    print(f"Recall@5:            {metrics.get('recall@5', 0.0):.4f}")
    print(f"Evidence F1@5:       {metrics.get('f1@5', 0.0):.4f}")
    print(f"Candidate Recall@20: {metrics.get('candidate_recall@20', 0.0):.4f}")
    print(f"MRR@10:              {metrics.get('mrr@10', 0.0):.4f}")
    if args.pipeline in ("A1", "A2"):
        print(f"Citation Validity:   {metrics.get('citation_validity')}")
        print(f"Average Rubric:      {metrics.get('average_rubric_score')}")
    print("=" * 60)


if __name__ == "__main__":
    main()
