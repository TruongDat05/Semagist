"""BRD v1 evaluation runner: Track A (oracle), Track B (product), retrieval diagnostics, replay, and comparison."""

from __future__ import annotations

from backend.app.agent.schemas import EvidenceView

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import tempfile
import time
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
import uuid
import yaml

from backend.app.agent.model_router import ModelRouter
from backend.app.agent.research import research_settings
from backend.app.agent.runs import (
    create_or_get_run,
    get_run,
    register_run_listener,
    shutdown_runs,
    unregister_run_listener,
)
from backend.app.agent.schemas import AgentRunRequest, EvidenceSpan
from backend.app.agent.self_healing import run_answering
from backend.app.agent.skills import ResearchWorkflow, resolve_workflow
from backend.app.cache.paper_store import (
    get_paper_chunks,
    get_paper_status,
    store_paper_and_chunks,
    store_paper_vectors,
)
from backend.app.core.config import Settings, get_settings, settings_context
from backend.app.core.db import _local, get_connection, init_db, transaction
from backend.app.core.schemas import EvidenceItem, EvidenceResult, PaperIngestRequest, PassageChunk
from backend.app.credits import grant_credits
from backend.app.providers.client import LLMClient, RetrievalClient
from backend.app.retrieval.chunking import chunk_paper
from backend.app.retrieval.context import digest, make_span, pack_evidence
from backend.app.retrieval.hybrid import retrieve_hybrid
from backend.app.routes.accounts import argon2id_hash, ensure_governance
from research.datasets.brd import (
    BRDGoldRecord,
    BRDInputRecord,
    build_caption_only_chunks,
    load_sources,
    load_split_records,
    sha256_file,
    sha256_text,
    validate_brd_dataset,
)
from research.evaluation.brd_metrics import (
    RUBRIC_VERSION,
    aggregate_brd_metrics,
    load_and_validate_judgments,
)
from research.evaluation.metrics import compute_retrieval_metrics

BENCH_OWNER_ID = "acct_brd_bench_owner"
BENCH_OWNER_EMAIL = "brd-bench@semagist.test"
PRODUCT_ONLY_MODES = frozenset({"fixture", "live", "replay"})


@contextmanager
def block_network_sockets():
    """Block AF_INET/AF_INET6 sockets during offline fixture/replay checks."""
    orig_socket = socket.socket
    orig_create = socket.create_connection

    class BlockedSocket(orig_socket):
        def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
            if family in (socket.AF_INET, socket.AF_INET6):
                raise RuntimeError("Network socket blocked in offline fixture/replay mode")
            super().__init__(family, type, proto, fileno)

    def blocked_create(*args, **kwargs):
        raise RuntimeError("Network connection blocked in offline fixture/replay mode")

    socket.socket = BlockedSocket
    socket.create_connection = blocked_create
    try:
        yield
    finally:
        socket.socket = orig_socket
        socket.create_connection = orig_create


def _load_benchmark_config(config_path: Path) -> Dict[str, Any]:
    return yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}


def _build_eval_settings(db_path: Path, mode: str, cfg: Dict[str, Any]) -> Settings:
    get_settings.cache_clear()
    base = get_settings().model_copy(deep=True)
    base.db_path = str(db_path)
    base.mock_providers = mode != "live"
    base.quotas.daily_agent_turns = -1
    base.quotas.daily_new_indexes = -1
    base.quotas.daily_semantic_retrievals = -1
    if mode != "live" and not base.api_url:
        base.api_url = "https://provider.test"
    if mode != "live" and not base.api_key:
        base.api_key = "fixture-unused"
    return base


def _compute_code_hashes() -> Dict[str, str]:
    """Compute product and evaluator hashes separately so measurement edits never look like product edits."""
    product: Dict[str, str] = {}
    evaluator: Dict[str, str] = {}
    for root, bucket in [("backend/app", product), ("configs", product), ("research", evaluator), ("scripts", evaluator)]:
        p = Path(root)
        if not p.exists():
            continue
        for path in sorted(p.rglob("*")):
            if path.is_file() and path.suffix in {".py", ".yaml", ".json"} and "__pycache__" not in path.parts:
                if "benchmarks/brd_v1" in str(path) or "corpora" in str(path):
                    continue
                bucket[str(path)] = sha256_file(path)
    return {
        "product_code_hash": digest(product),
        "evaluator_code_hash": digest(evaluator),
    }


def _validate_preflight(preflight_path: Optional[Path], settings: Settings) -> Dict[str, Any]:
    if not preflight_path or not preflight_path.is_file():
        raise ValueError("Live evaluation requires a valid --provider-preflight JSON file")
    data = json.loads(preflight_path.read_text(encoding="utf-8"))
    if data.get("mode") != "live" or data.get("passed") is not True:
        raise ValueError("Provider preflight did not pass in live mode")

    from urllib.parse import urlsplit, urlunsplit
    from backend.app.agent.prompts import ANSWERING_PROMPT_VERSION

    def endpoint(value: str) -> str:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc.split("@")[-1], parts.path, "", ""))

    retrieval_client = RetrievalClient(settings=settings)
    expected_gw = endpoint(settings.api_url.rstrip("/").removesuffix("/v1") + "/v1/chat/completions")
    expected_emb = endpoint(retrieval_client.embedding_url)
    expected_rer = endpoint(retrieval_client.rerank_url)

    if data.get("gateway") != expected_gw:
        raise ValueError(f"Preflight gateway mismatch: {data.get('gateway')} != {expected_gw}")
    if data.get("embedding_endpoint") != expected_emb:
        raise ValueError(f"Preflight embedding endpoint mismatch: {data.get('embedding_endpoint')} != {expected_emb}")
    if data.get("rerank_endpoint") != expected_rer:
        raise ValueError(f"Preflight rerank endpoint mismatch: {data.get('rerank_endpoint')} != {expected_rer}")
    if data.get("prompt_version") != ANSWERING_PROMPT_VERSION:
        raise ValueError(f"Preflight prompt_version mismatch: {data.get('prompt_version')} != {ANSWERING_PROMPT_VERSION}")
    if data.get("schema_version") != "1":
        raise ValueError("Preflight schema_version mismatch")

    ops = data.get("operations", [])
    successful_ops = {r.get("operation") for r in ops if r.get("status") == "success"}
    if not {"draft0", "audit0", "embedding", "rerank"} <= successful_ops:
        raise ValueError(f"Preflight missing required successful operations: {successful_ops}")
    for op in ops:
        if op.get("operation") in {"draft0", "audit0"} and op.get("requested_model") != settings.models.generator:
            raise ValueError(
                f"Preflight chat model mismatch: {op.get('requested_model')} != {settings.models.generator}"
            )
    return data


def _provision_isolated_owner(db_path: Path) -> None:
    """Create a verified non-admin owner with evaluation credit allowance and memory disabled."""
    init_db(str(db_path))
    now = time.time()
    with transaction(str(db_path)) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO accounts (
                account_id, email, password_hash, full_name, phone, personal_info,
                research_interests, verified, created_at
            ) VALUES (?, ?, ?, 'BRD Benchmark Owner', '', '', 'BRD Evaluation', 1, ?)
            """,
            (BENCH_OWNER_ID, BENCH_OWNER_EMAIL, argon2id_hash("brd-bench-local-pw-1234"), now),
        )
        ensure_governance(conn, BENCH_OWNER_ID, role="user")
        conn.execute(
            "INSERT OR IGNORE INTO profiles(owner_id, name, research_area, memory_enabled) VALUES (?, ?, ?, 0)",
            (BENCH_OWNER_ID, "BRD Benchmark Owner", "CS/AI Research Evaluation"),
        )
        conn.execute(
            """
            INSERT INTO account_plans(owner_id, plan, expires_at, updated_at)
            VALUES (?, 'max', ?, ?)
            ON CONFLICT(owner_id) DO UPDATE SET plan='max', expires_at=excluded.expires_at, updated_at=excluded.updated_at
            """,
            (BENCH_OWNER_ID, now + 30 * 86400, now),
        )
        # Evaluation-only database: permit complete paired suites without
        # changing production quotas or dropping accounting rows.
        from backend.app.credits import update_credit_settings
        update_credit_settings(BENCH_OWNER_ID, {'max_tokens_5h':100_000_000,'max_tokens_7d':100_000_000},conn=conn)
        conn.execute('UPDATE billing_settings SET daily_budget_usd=10000, monthly_budget_usd=100000 WHERE id=1')
        grant_credits(
            BENCH_OWNER_ID,
            100000,
            "max",
            "brd-eval-allowance",
            expires_at=now + 30 * 86400,
            conn=conn,
        )


async def _seed_owner_corpus(
    sources: Dict[str, Dict[str, Any]],
    inputs: List[BRDInputRecord],
    settings: Settings,
    *,
    mode: str,
) -> Dict[str, str]:
    """Seed all 10 full papers + any caption-only variants privately for BENCH_OWNER_ID."""
    paper_id_map: Dict[str, str] = {}
    retrieval = RetrievalClient(settings=settings, mock=(mode != "live"))
    emb_model = settings.retrieval.embedding_model

    async def _seed_one(runtime_pid: str, req: PaperIngestRequest, content_hash: str) -> None:
        chunks = chunk_paper(req.paragraphs, max_tokens=settings.retrieval.max_passage_tokens, paper_id=runtime_pid)
        store_paper_and_chunks(
            runtime_pid,
            BENCH_OWNER_ID,
            req,
            content_hash,
            chunks,
            lexical_ready=True,
            semantic_ready=False,
            db_path=settings.db_path,
            verified_source=None,
        )
        vectors: List[List[float]] = []
        batch_size = 32
        for i in range(0, len(chunks), batch_size):
            batch_texts = [c.text for c in chunks[i : i + batch_size]]
            vecs = await retrieval.get_embeddings(batch_texts, prefix="passage: ", mock=(mode != "live"))
            vectors.extend(vecs)
        if vectors and len(vectors) == len(chunks):
            store_paper_vectors(
                runtime_pid,
                BENCH_OWNER_ID,
                {c.passage_id: vec for c, vec in zip(chunks, vectors)},
                model_id=emb_model,
                db_path=settings.db_path,
            )

    for ver_id, rec in sources.items():
        runtime_pid = f"brd_{ver_id.replace('.', '_')}"
        req = PaperIngestRequest.model_validate(rec["ingest"])
        await _seed_one(runtime_pid, req, rec["content_hash"])
        paper_id_map[ver_id] = runtime_pid

    for inp in inputs:
        if inp.source_variant == "caption_only" and inp.caption_only_source is not None:
            cap_ver_id = f'caption:{inp.case_id}:{inp.caption_only_source.paper_id}'
            if cap_ver_id not in paper_id_map:
                runtime_pid = f"brd_cap_{digest([cap_ver_id])[:12]}"
                req, _ = build_caption_only_chunks(inp, BENCH_OWNER_ID)
                chash = sha256_text(req.model_dump_json())
                await _seed_one(runtime_pid, req, chash)
                paper_id_map[cap_ver_id] = runtime_pid

    return paper_id_map


def _oracle_workflow_for_case(inp: BRDInputRecord, gold: BRDGoldRecord) -> ResearchWorkflow:
    skills: List[str] = []
    if gold.case_type == "ideas_experiment":
        if "design_experiment" in gold.acceptable_behaviors:
            skills = ["experiments"]
        else:
            skills = ["ideas"]
    elif inp.comparison_paper_ids:
        skills = ["compare"]
    elif "YC5" in gold.requirement_ids or "YC6" in gold.requirement_ids:
        skills = ["derive"]
    elif "YC11" in gold.requirement_ids:
        skills = ["gap_analysis"]
    else:
        skills = ["explain"]
    depth = inp.depth or ("concise" if gold.interaction_constraints.max_sentences == 1 else "standard")
    return resolve_workflow(inp.question, skills, depth, legacy_intent="ideas" if gold.case_type == "ideas_experiment" else "analysis")


def _build_or_load_oracle_cache(
    dataset_dir: Path,
    split: str,
    sources: Dict[str, Dict[str, Any]],
    inputs: List[BRDInputRecord],
    golds: List[BRDGoldRecord],
    settings: Settings,
) -> Dict[str, Any]:
    """Freeze exact PassageChunk objects for Track A so paired baseline/candidate views cannot drift."""
    cache_dir = Path("artifacts/brd_v1/oracle_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    dataset_manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    expected_key = digest([
        dataset_manifest.get("sources_sha256"),
        dataset_manifest.get(f"inputs_{split}_sha256"),
        dataset_manifest.get(f"gold_{split}_sha256"),
    ])
    cache_file = cache_dir / f"{dataset_dir.name}_{split}_{expected_key[:16]}_chunks_v3.json"
    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if cached.get("dataset_binding") == expected_key:
            return cached

    # Build deterministic chunks per paper once from the frozen sources.ingest.jsonl
    all_paper_chunks: Dict[str, List[PassageChunk]] = {}
    for ver_id, rec in sources.items():
        req = PaperIngestRequest.model_validate(rec["ingest"])
        all_paper_chunks[ver_id] = chunk_paper(req.paragraphs, max_tokens=400, paper_id=ver_id)

    cases_cache: Dict[str, Any] = {}
    for inp, gld in zip(inputs, golds):
        if not gld.track_a_eligible:
            continue
        if inp.source_variant == "caption_only" and inp.caption_only_source is not None:
            _, cap_chunks = build_caption_only_chunks(inp, BENCH_OWNER_ID)
            primary_pid = inp.caption_only_source.paper_id
            primary_chunks = [c.model_copy(update={"paper_id": primary_pid}) for c in cap_chunks]
            comp_chunks: Dict[str, List[PassageChunk]] = {}
        else:
            primary_pid = gld.participating_paper_ids[0]
            comp_pids = [p for p in gld.participating_paper_ids[1:]]
            # Pick support_sets[0] paragraphs if present; otherwise first 4 chunks of the paper (YC14 abstention)
            if gld.support_sets:
                wanted_by_paper: Dict[str, List[str]] = {}
                for sp in gld.support_sets[0]:
                    wanted_by_paper.setdefault(sp.paper_id, []).append(sp.paragraph_id)
                primary_pids = set(wanted_by_paper.get(primary_pid, []))
                primary_chunks = [c for c in all_paper_chunks[primary_pid] if c.parent_passage_id in primary_pids]
                if not primary_chunks:
                    primary_chunks = all_paper_chunks[primary_pid][:3]
                comp_chunks = {}
                for cpid in comp_pids:
                    cw = set(wanted_by_paper.get(cpid, []))
                    comp_chunks[cpid] = [c for c in all_paper_chunks[cpid] if c.parent_passage_id in cw] or all_paper_chunks[cpid][:2]
            else:
                # YC14 insufficient evidence: supply representative abstract + experiment chunks from the permitted paper
                pchunks = all_paper_chunks[primary_pid]
                picked = [c for c in pchunks if any(k in c.text.lower() for k in ("abstract", "experiment", "table", "train"))][:4]
                primary_chunks = picked or pchunks[:4]
                comp_chunks = {}

        cases_cache[inp.case_id] = {
            "primary_paper_id": primary_pid,
            "primary_chunks": [c.model_dump(mode="json") for c in primary_chunks],
            "comparison_chunks": {
                cpid: [c.model_dump(mode="json") for c in clist]
                for cpid, clist in comp_chunks.items()
            },
        }

    payload = {"dataset_binding": expected_key, "cases": cases_cache}
    with tempfile.NamedTemporaryFile(mode='w', dir=cache_dir, delete=False, encoding='utf-8') as temporary:
        json.dump(payload, temporary, ensure_ascii=False, indent=2)
    os.replace(temporary.name, cache_file)
    return payload


def _extract_raw_citation_tokens(text: str) -> List[str]:
    import re
    return list(dict.fromkeys(
        m.group(1)
        for m in re.finditer(r"\[([A-Za-z0-9_.-]{3,120})\](?!\()", text or "")
        if not re.fullmatch(r"\d+(?:,\s*\d+)*", m.group(1))
    ))


def _check_control_tag_leak(answer_text: str, blocks: List[Dict[str, Any]]) -> bool:
    import re
    combined = (answer_text or "") + "\n" + "\n".join(b.get("text", "") for b in blocks)
    return bool(re.search(r"</?(?:follow_ups|answer_meta|think|reasoning|thought)\b", combined, re.I))


def _check_unsolicited_suggestions(gold: BRDGoldRecord, follow_ups: List[str], status: str) -> bool:
    policy = gold.interaction_constraints.follow_ups_policy
    if status in {"failed", "cancelled"} and follow_ups:
        return True
    if policy == "must_be_empty" and len(follow_ups) > 0:
        return True
    return False


def _check_support_set_exposed(
    admitted_spans: List[Dict[str, Any]],
    gold: BRDGoldRecord,
    runtime_to_ver_id: Dict[str, str],
) -> bool:
    if not gold.support_sets:
        return True
    exposed_pairs = set()
    for sp in admitted_spans:
        raw_pid = sp.get("paper_id", "")
        ver_pid = runtime_to_ver_id.get(raw_pid, raw_pid)
        parent = sp.get("parent_passage_id", "")
        # Strip cmp_<hash>_ prefix if comparison span
        if parent.startswith("cmp_"):
            parts = parent.split("_", 2)
            if len(parts) == 3:
                parent = parts[2]
        exposed_pairs.add((ver_pid, parent))
    for sset in gold.support_sets:
        needed = {(ref.paper_id, ref.paragraph_id) for ref in sset}
        if needed <= exposed_pairs:
            return True
    return False


def _collect_usage_from_attempts(attempts: List[Dict[str, Any]]) -> Tuple[int, int, int, bool]:
    in_tok = sum(int(a.get("input_tokens", 0)) for a in attempts if not a.get("admission_denied"))
    out_tok = sum(int(a.get("output_tokens", 0)) for a in attempts if not a.get("admission_denied"))
    cached = sum(int(a.get("cached_tokens", 0)) for a in attempts if not a.get("admission_denied"))
    est = any(bool(a.get("usage_estimated")) for a in attempts if not a.get("admission_denied"))
    return in_tok, out_tok, cached, est


async def _run_track_a_case(
    inp: BRDInputRecord,
    gold: BRDGoldRecord,
    oracle_case: Dict[str, Any],
    settings: Settings,
    sources: Dict[str, Dict[str, Any]],
    *,
    deep_research: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    primary_pid = oracle_case["primary_paper_id"]
    primary_chunks = [PassageChunk.model_validate(c) for c in oracle_case["primary_chunks"]]
    source_ver = "caption-only-1.0" if inp.source_variant == "caption_only" else sources[primary_pid]["ingest"]["version"]
    comp_spans: List[EvidenceSpan] = []
    for cpid, clist in oracle_case["comparison_chunks"].items():
        c_ver = sources[cpid]["ingest"]["version"]
        c_title = sources[cpid]["ingest"]["title"]
        c_url = sources[cpid]["ingest"]["canonical_url"]
        for raw_c in clist:
            ch = PassageChunk.model_validate(raw_c)
            sp = make_span(ch, cpid, BENCH_OWNER_ID, c_ver)
            cmp_parent = "cmp_" + digest(cpid)[:12] + "_" + sp.parent_passage_id
            cmp_hash = digest([BENCH_OWNER_ID, cpid, cmp_parent, sp.text_hash])[:8]
            comp_spans.append(
                sp.model_copy(update={
                    "span_id": f"sp_{cmp_hash}",
                    "parent_passage_id": cmp_parent,
                    "source_type": "comparison",
                    "source_title": c_title,
                    "source_url": c_url,
                    "section_path": f"Comparison paper: {c_title} / {sp.section_path}",
                })
            )

    async def oracle_retrieve(*, query, chunks, mode, top_k, paper_id, owner_id, request_id, retrieval_config, **kwargs):
        items = [
            EvidenceItem(
                passage_id=ch.parent_passage_id,
                parent_passage_id=ch.parent_passage_id,
                paper_id=paper_id,
                rank=idx + 1,
                score=1.0,
                section_heading=ch.section_path.split(" / ")[-1],
                section_path=ch.section_path,
                text=ch.text,
                locator=ch.locator,
                contributing_chunks=[ch.passage_id],
                fingerprint=ch.fingerprint,
                section_id=ch.section_id,
            )
            for idx, ch in enumerate(chunks)
        ]
        return EvidenceResult(
            request_id=request_id,
            paper_id=paper_id,
            status="ok",
            retrieval_mode="oracle",
            evidence=items,
            candidate_passage_ids=[ch.passage_id for ch in chunks],
        )

    workflow = _oracle_workflow_for_case(inp, gold)
    resolved_settings = research_settings(settings, workflow.depth, deep_research=deep_research)
    # Identical evidence admission in both modes: only reasoning/audit differs.
    resolved_settings.answering.max_unique_parent_evidence = 24
    resolved_settings.answering.max_spans = 48
    resolved_settings.answering.max_context_bytes = 48000
    resolved_settings.limits.model_context_tokens = max(resolved_settings.limits.model_context_tokens or 0,65536)
    resolved_settings.limits.max_input_tokens = max(resolved_settings.limits.max_input_tokens,180000)
    router = ModelRouter(settings=resolved_settings)
    gateway = LLMClient(mock=(settings.mock_providers))
    events: List[Dict[str, Any]] = []
    raw_deltas: List[str] = []

    def on_event(ev: Dict[str, Any]) -> None:
        if ev.get("type") == "delta" and ev.get("delta"):
            raw_deltas.append(ev["delta"])
        events.append(ev)

    started = time.monotonic()
    unexpected_err = None
    try:
        res = await run_answering(
            f"brd_a_{inp.case_id}",
            primary_pid,
            BENCH_OWNER_ID,
            inp.question,
            method_id="P1",
            settings=resolved_settings,
            router=router,
            gateway=gateway,
            on_event=on_event,
            chunks=primary_chunks,
            source_version=source_ver,
            retrieve=oracle_retrieve,
            response_intent="ideas" if workflow.allows_proposals else "analysis",
            response_language=gold.interaction_constraints.requested_language or inp.language,
            workflow=workflow,
            supplemental_spans=comp_spans,
            conversation_context=inp.history,
            stream_tokens=not deep_research,
            deep_research=deep_research,
        )
    except Exception as exc:
        unexpected_err = f"{type(exc).__name__}: {exc}"
        res = None
    wall_s = time.monotonic() - started

    raw_stream = "".join(raw_deltas)
    actual_views = getattr(getattr(res, 'verification_trace', None), 'evidence_views', []) if res else []
    if not actual_views:
        actual_views = getattr(getattr(router, 'answering_trace', None), 'evidence_views', [])
    admitted_view = EvidenceView.model_validate(actual_views[0]) if actual_views else EvidenceView(
        spans=[],context_hash=digest([]),parent_ids=[],token_estimate=0)
    source_hash = admitted_view.context_hash

    blocks_dump = [b.model_dump(mode="json") for b in res.answer_blocks] if res else []
    answer_text = "\n\n".join(b["text"] for b in blocks_dump)
    ev_dump = [e.model_dump(mode="json") for e in res.evidence] if res else []
    valid_ev_ids = {e["passage_id"] for e in ev_dump}
    final_cids = [cid for b in blocks_dump for cid in b.get("evidence_ids", [])]
    invalid_final = any(cid not in valid_ev_ids for cid in final_cids)
    raw_cids = _extract_raw_citation_tokens(raw_stream)
    raw_invalid_count = sum(1 for cid in raw_cids if cid not in valid_ev_ids)

    attempts = [a.model_dump(mode="json") for a in router.attempts]
    in_tok, out_tok, cached_tok, usage_est = _collect_usage_from_attempts(attempts)
    status_val = res.status.value if res else "failed"
    follow_ups = list(res.follow_ups) if res else []

    raw_output_payload = {
        "status": status_val,
        "answer_blocks": blocks_dump,
        "follow_ups": follow_ups,
        "limitations": res.limitations if res else None,
        "error_message": res.error_message if res else unexpected_err,
    }
    raw_output_hash = digest(raw_output_payload)

    result_row = {
        "case_id": inp.case_id,
        "requirement_ids": gold.requirement_ids,
        "track": "oracle",
        "status": status_val,
        "unexpected_error": unexpected_err,
        "serving_model": res.serving_model if res else settings.models.generator,
        "retrieval_mode": "oracle",
        "retrieval_degraded": False,
        "admitted_view_hash": source_hash,
        "source_hash": source_hash,
        "raw_output_hash": raw_output_hash,
        "answer_text": answer_text,
        "answer_blocks": blocks_dump,
        "follow_ups": follow_ups,
        "limitations": res.limitations if res else None,
        "evidence": ev_dump,
        "emitted_citation_ids": final_cids,
        "invalid_final_citation": invalid_final,
        "raw_invalid_citation_count": raw_invalid_count,
        "control_tag_leaked": _check_control_tag_leak(answer_text, blocks_dump),
        "unsolicited_suggestions_violation": _check_unsolicited_suggestions(gold, follow_ups, status_val),
        "evidence_delivery_eligible": False,
        "support_set_exposed": True,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "reasoning_tokens": sum(int(a.get("reasoning_tokens", 0) or 0) for a in attempts),
        "reasoning_active": bool(res and res.answering_metadata and res.answering_metadata.reasoning_active),
        "deep_research": bool(deep_research),
        "usage_estimated": usage_est,
        "wall_seconds": round(wall_s, 4),
        "answering_metadata": res.answering_metadata.model_dump(mode="json") if res and res.answering_metadata else None,
    }
    trace_payload = {
        "case_id": inp.case_id,
        "track": "oracle",
        "workflow": {"skills": list(workflow.skills), "depth": workflow.depth},
        "admitted_view": admitted_view.model_dump(mode="json"),
        "raw_stream_text": raw_stream,
        "attempts": attempts,
        "verification_trace": res.verification_trace.model_dump(mode="json") if res and res.verification_trace else None,
        "events_count": len(events),
    }
    return result_row, trace_payload


async def _run_track_b_case(
    inp: BRDInputRecord,
    gold: BRDGoldRecord,
    paper_id_map: Dict[str, str],
    settings: Settings,
    *,
    deep_research: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Run one case through the real create_or_get_run product worker with record-only observers."""
    import backend.app.agent.runs as runs_mod
    import backend.app.agent.scope as scope_mod
    import backend.app.agent.self_healing as sh_mod

    runtime_to_ver = {v: k for k, v in paper_id_map.items()}
    target_ver_pid = f"caption:{inp.case_id}:{inp.caption_only_source.paper_id}" if (inp.source_variant == "caption_only" and inp.caption_only_source) else inp.paper_id
    runtime_pid = paper_id_map[target_ver_pid]
    comp_runtime_pids = [paper_id_map[cp] for cp in inp.comparison_paper_ids]

    req = AgentRunRequest(
        request_id=f"brd_b_{inp.case_id}_{uuid.uuid4().hex[:8]}",
        paper_id=runtime_pid,
        question=inp.question,
        history=inp.history,
        research_mode="ask_paper",
        response_depth=inp.depth or "standard",
        external_search=inp.external_search,
        deep_research=bool(deep_research),
        comparison_paper_ids=comp_runtime_pids,
    )

    observed: Dict[str, Any] = {
        "planner": None,
        "retrieval_candidates": [],
        "admitted_spans": [],
        "admitted_view_hash": None,
        "retrieval_mode": None,
        "fallback_reason": None,
    }

    orig_plan = scope_mod.plan_research
    orig_retrieve = sh_mod.retrieve_hybrid
    orig_pack = sh_mod.pack_evidence
    orig_merge = sh_mod.merge_source_views

    async def observed_plan(*args, **kwargs):
        plan = await orig_plan(*args, **kwargs)
        observed["planner"] = plan.model_dump(mode="json")
        return plan

    async def observed_retrieve(*args, **kwargs):
        res = await orig_retrieve(*args, **kwargs)
        observed["retrieval_candidates"] = list(res.candidate_passage_ids)
        observed["retrieval_mode"] = res.retrieval_mode
        observed["fallback_reason"] = res.fallback_reason
        return res

    def observed_pack(*args, **kwargs):
        view = orig_pack(*args, **kwargs)
        observed["admitted_view_hash"] = view.context_hash
        observed["admitted_spans"] = [s.model_dump(mode="json") for s in view.spans]
        return view

    def observed_merge(*args, **kwargs):
        view = orig_merge(*args, **kwargs)
        observed["admitted_view_hash"] = view.context_hash
        observed["admitted_spans"] = [s.model_dump(mode="json") for s in view.spans]
        return view

    # Record-only neutral observers installed around worker dispatch and restored on teardown.
    scope_mod.plan_research = observed_plan
    sh_mod.retrieve_hybrid = observed_retrieve
    sh_mod.pack_evidence = observed_pack
    sh_mod.merge_source_views = observed_merge

    started = time.monotonic()
    run_id = None
    q = None
    raw_deltas: List[str] = []
    sse_events: List[Dict[str, Any]] = []
    unexpected_err = None
    try:
        initial_resp, _, _ = await create_or_get_run(req, BENCH_OWNER_ID)
        run_id = initial_resp.run_id
        q, history_events = register_run_listener(BENCH_OWNER_ID, run_id)
        sse_events.extend(history_events)
        # Await the real worker task
        task = runs_mod._active_run_tasks.get((BENCH_OWNER_ID, run_id))
        if task is not None:
            await task
        # Drain queued events
        while not q.empty():
            ev = q.get_nowait()
            sse_events.append(ev)
            if ev.get("type") == "delta" and ev.get("delta"):
                raw_deltas.append(ev["delta"])
    except Exception as exc:
        unexpected_err = f"{type(exc).__name__}: {exc}"
    finally:
        if q is not None and run_id is not None:
            unregister_run_listener(BENCH_OWNER_ID, run_id, q)
        scope_mod.plan_research = orig_plan
        sh_mod.retrieve_hybrid = orig_retrieve
        sh_mod.pack_evidence = orig_pack
        sh_mod.merge_source_views = orig_merge

    wall_s = time.monotonic() - started
    conn = get_connection(settings.db_path)
    row = conn.execute("SELECT * FROM runs WHERE run_id = ? AND owner_id = ?", (run_id, BENCH_OWNER_ID)).fetchone() if run_id else None
    final_resp = get_run(run_id, BENCH_OWNER_ID) if run_id else None

    vtrace = json.loads(row["verification_trace"]) if row and row["verification_trace"] else None
    # Candidate admission may evaluate a larger view and then reject it after
    # reserving audits. Only the worker's actual selected views count as delivery.
    actual_views = (vtrace or {}).get('evidence_views') or []
    if actual_views:
        observed['admitted_view_hash'] = actual_views[-1]['context_hash']
        observed['admitted_spans'] = actual_views[-1]['spans']
    attempts = vtrace.get("attempts", []) if vtrace else []
    in_tok, out_tok, cached_tok, usage_est = _collect_usage_from_attempts(attempts)
    # Include planning/usage ledger tokens if recorded outside router.attempts
    if run_id:
        led = conn.execute(
            "SELECT COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0), COALESCE(SUM(cached_tokens),0), MAX(usage_is_estimated) "
            "FROM usage_ledger WHERE owner_id=? AND run_id=?",
            (BENCH_OWNER_ID, run_id),
        ).fetchone()
        if led:
            in_tok = max(in_tok, int(led[0] or 0))
            out_tok = max(out_tok, int(led[1] or 0))
            cached_tok = max(cached_tok, int(led[2] or 0))
            if led[3]:
                usage_est = True

    blocks_dump = [b.model_dump(mode="json") for b in (final_resp.answer_blocks or [])] if final_resp else []
    answer_text = "\n\n".join(b["text"] for b in blocks_dump)
    ev_dump = [e.model_dump(mode="json") for e in (final_resp.evidence or [])] if final_resp else []
    valid_ev_ids = {e["passage_id"] for e in ev_dump}
    final_cids = [cid for b in blocks_dump for cid in b.get("evidence_ids", [])]
    invalid_final = any(cid not in valid_ev_ids for cid in final_cids)
    raw_stream = "".join(raw_deltas)
    raw_cids = _extract_raw_citation_tokens(raw_stream)
    raw_invalid_count = sum(1 for cid in raw_cids if cid not in valid_ev_ids)

    status_val = final_resp.status.value if final_resp else "failed"
    follow_ups = list(final_resp.follow_ups) if final_resp else []
    source_hash = observed["admitted_view_hash"] or sha256_text(f"no_view:{runtime_pid}:{inp.case_id}")
    retrieval_mode_val = (final_resp.retrieval_mode if final_resp else None) or observed["retrieval_mode"]
    retrieval_fallback = (final_resp.retrieval_fallback_reason if final_resp else None) or observed["fallback_reason"]
    retrieval_degraded = bool(retrieval_fallback) or (retrieval_mode_val not in {None, settings.retrieval.default_mode})

    ev_delivery_eligible = bool(gold.track_a_eligible and gold.support_sets and inp.source_variant == "full_paper")
    support_exposed = _check_support_set_exposed(observed["admitted_spans"], gold, runtime_to_ver) if ev_delivery_eligible else True

    r_metrics = None
    if ev_delivery_eligible and gold.support_sets:
        # Compute Recall@5 / Candidate Recall@20 against primary paper's support paragraphs
        primary_ver = gold.participating_paper_ids[0]
        ref_sets = [[sp.paragraph_id for sp in sset if sp.paper_id == primary_ver] for sset in gold.support_sets]
        ref_sets = [rs for rs in ref_sets if rs]
        if ref_sets:
            admitted_parents = [
                sp.get("parent_passage_id", "")
                for sp in observed["admitted_spans"]
                if sp.get("source_type") == "paper"
            ]
            r_metrics = compute_retrieval_metrics(
                admitted_parents,
                ref_sets,
                k=5,
                candidate_predictions=observed["retrieval_candidates"],
            )

    raw_output_payload = {
        "status": status_val,
        "answer_blocks": blocks_dump,
        "follow_ups": follow_ups,
        "limitations": final_resp.limitations if final_resp else None,
        "error_message": final_resp.error_message if final_resp else unexpected_err,
    }
    raw_output_hash = digest(raw_output_payload)

    result_row = {
        "case_id": inp.case_id,
        "requirement_ids": gold.requirement_ids,
        "track": "product",
        "run_id": run_id,
        "status": status_val,
        "unexpected_error": unexpected_err,
        "serving_model": (row["serving_model"] if row and "serving_model" in row.keys() else None) or settings.models.generator,
        "retrieval_mode": retrieval_mode_val,
        "retrieval_fallback_reason": retrieval_fallback,
        "retrieval_degraded": retrieval_degraded,
        "admitted_view_hash": observed["admitted_view_hash"],
        "source_hash": source_hash,
        "raw_output_hash": raw_output_hash,
        "answer_text": answer_text,
        "answer_blocks": blocks_dump,
        "follow_ups": follow_ups,
        "limitations": final_resp.limitations if final_resp else None,
        "evidence": ev_dump,
        "emitted_citation_ids": final_cids,
        "invalid_final_citation": invalid_final,
        "raw_invalid_citation_count": raw_invalid_count,
        "control_tag_leaked": _check_control_tag_leak(answer_text, blocks_dump),
        "unsolicited_suggestions_violation": _check_unsolicited_suggestions(gold, follow_ups, status_val),
        "evidence_delivery_eligible": ev_delivery_eligible,
        "support_set_exposed": support_exposed,
        "retrieval_recall_5": r_metrics["recall@5"] if r_metrics else None,
        "retrieval_cand_recall_20": r_metrics["candidate_recall@20"] if r_metrics else None,
        "retrieval_f1_5": r_metrics["f1@5"] if r_metrics else None,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "reasoning_tokens": sum(int(a.get("reasoning_tokens", 0) or 0) for a in attempts),
        "reasoning_active": bool(final_resp and final_resp.answering_metadata and final_resp.answering_metadata.reasoning_active),
        "deep_research": bool(deep_research),
        "usage_estimated": usage_est,
        "wall_seconds": round(wall_s, 4),
        "answering_metadata": final_resp.answering_metadata.model_dump(mode="json") if final_resp and final_resp.answering_metadata else None,
        "research_options": json.loads(row["research_options"]) if row and row["research_options"] else None,
    }
    trace_payload = {
        "case_id": inp.case_id,
        "track": "product",
        "run_id": run_id,
        "planner": observed["planner"],
        "retrieval_candidates": observed["retrieval_candidates"],
        "admitted_spans": observed["admitted_spans"],
        "admitted_view_hash": observed["admitted_view_hash"],
        "raw_stream_text": raw_stream,
        "verification_trace": vtrace,
        "sse_events_count": len(sse_events),
    }
    return result_row, trace_payload


async def _run_retrieval_diagnostic_case(
    inp: BRDInputRecord,
    gold: BRDGoldRecord,
    paper_id_map: Dict[str, str],
    settings: Settings,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    target_pid = gold.participating_paper_ids[0]
    runtime_pid = paper_id_map[target_pid]
    chunks = get_paper_chunks(runtime_pid, BENCH_OWNER_ID, db_path=settings.db_path)
    status = get_paper_status(runtime_pid, BENCH_OWNER_ID, db_path=settings.db_path)
    started = time.monotonic()
    res = await retrieve_hybrid(
        query=inp.question,
        chunks=chunks,
        mode=settings.retrieval.default_mode,
        top_k=settings.answering.initial_top_k,
        paper_id=runtime_pid,
        owner_id=BENCH_OWNER_ID,
        request_id=f"brd_ret_{inp.case_id}",
        retrieval_config=settings.retrieval,
    )
    packed = pack_evidence(
        res.evidence,
        chunks=chunks,
        paper_id=runtime_pid,
        owner_id=BENCH_OWNER_ID,
        source_version=status.version,
        config=settings.answering,
        with_equation_context=True,
    )
    wall_s = time.monotonic() - started
    admitted_spans = [s.model_dump(mode="json") for s in packed.spans]
    runtime_to_ver = {v: k for k, v in paper_id_map.items()}
    support_exposed = _check_support_set_exposed(admitted_spans, gold, runtime_to_ver)
    ref_sets = [[sp.paragraph_id for sp in sset if sp.paper_id == target_pid] for sset in gold.support_sets]
    ref_sets = [rs for rs in ref_sets if rs]
    admitted_parents = [s.parent_passage_id for s in packed.spans]
    r_metrics = compute_retrieval_metrics(
        admitted_parents,
        ref_sets,
        k=5,
        candidate_predictions=res.candidate_passage_ids,
    )
    row = {
        "case_id": inp.case_id,
        "requirement_ids": gold.requirement_ids,
        "track": "retrieval",
        "status": "completed",
        "retrieval_mode": res.retrieval_mode,
        "retrieval_fallback_reason": res.fallback_reason,
        "retrieval_degraded": bool(res.fallback_reason),
        "evidence_delivery_eligible": True,
        "support_set_exposed": support_exposed,
        "retrieval_recall_5": r_metrics["recall@5"],
        "retrieval_cand_recall_20": r_metrics["candidate_recall@20"],
        "retrieval_f1_5": r_metrics["f1@5"],
        "source_hash": packed.context_hash,
        "raw_output_hash": sha256_text(packed.context_hash),
        "wall_seconds": round(wall_s, 4),
        "input_tokens": 0,
        "output_tokens": 0,
    }
    trace = {
        "case_id": inp.case_id,
        "track": "retrieval",
        "candidate_passage_ids": res.candidate_passage_ids,
        "admitted_parents": admitted_parents,
        "provider_operations": res.provider_operations,
    }
    return row, trace


def _write_run_report(output_dir: Path, manifest: Dict[str, Any], metrics: Dict[str, Any]) -> None:
    lines = [
        f"# BRD v1 Run Report — {manifest['track']} ({manifest['mode']} / {manifest['split']} / {manifest['phase']})",
        "",
        f"- **Model:** `{manifest['model']}`",
        f"- **Prompt version:** `{manifest['prompt_version']}`",
        f"- **Product code hash:** `{manifest['product_code_hash']}`",
        f"- **Dataset SHA-256:** `{manifest['dataset_sha256']}`",
        f"- **Cases attempted:** {metrics.get('total_cases')} / {metrics.get('expected_cases')}",
        f"- **Failed runs:** {metrics.get('failed_runs')}",
        f"- **Degraded retrieval runs:** {metrics.get('degraded_retrieval_runs')}",
    ]
    if metrics.get("graded"):
        lines.extend([
            f"- **Pass count:** {metrics.get('pass_count')} / {metrics.get('total_cases')} ({metrics.get('pass_rate'):.1%})" if metrics.get("pass_rate") is not None else "- **Pass count:** N/A",
            f"- **Factual precision:** {metrics.get('factual_precision')}",
            f"- **Expected-fact coverage:** {metrics.get('expected_fact_coverage')}",
            f"- **Citation entailment:** {metrics.get('citation_entailment_precision')}",
            f"- **Citation completeness:** {metrics.get('citation_completeness')}",
            f"- **Evidence delivery sufficiency:** {metrics.get('evidence_delivery_sufficiency')}",
            f"- **All gates passed:** `{metrics.get('all_gates_passed')}`",
        ])
    else:
        lines.append(f"- **Semantic quality:** `{metrics.get('semantic_quality', 'not_evaluated')}`")
    (output_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def _run_brd_async(
    *,
    dataset_dir: Path,
    config_path: Path,
    track: Literal["oracle", "product", "retrieval"],
    mode: Literal["fixture", "live", "replay"],
    split: Literal["dev", "acceptance"],
    phase: Literal["baseline", "candidate"],
    output_dir: Path,
    limit: Optional[int] = None,
    sentinels_only: bool = False,
    deep_research: bool = False,
    case_ids: Optional[Sequence[str]] = None,
    provider_preflight: Optional[Path] = None,
    replay_dir: Optional[Path] = None,
    resume: bool = False,
) -> Dict[str, Any]:
    cfg = _load_benchmark_config(config_path)
    corpus_dir = Path(cfg["dataset"]["corpus_dir"])
    brd_path = Path("docs/Semagist_Agent_BRD.md")
    dataset_summary = validate_brd_dataset(dataset_dir, corpus_dir, brd_path, require_accepted_reviews=True)
    sources, _ = load_sources(dataset_dir)
    inputs, golds = load_split_records(dataset_dir, split)

    selected_pairs = list(zip(inputs, golds))
    if track == "oracle":
        selected_pairs = [(i, g) for i, g in selected_pairs if g.track_a_eligible]
    elif track == "retrieval":
        selected_pairs = [(i, g) for i, g in selected_pairs if g.track_a_eligible and g.support_sets and i.source_variant == "full_paper"]
    unfiltered_total = len(selected_pairs)
    if sentinels_only:
        selected_pairs = [(i, g) for i, g in selected_pairs if g.sentinel]
    if case_ids:
        wanted = {c.strip() for c in case_ids if c.strip()}
        selected_pairs = [(i, g) for i, g in selected_pairs if i.case_id in wanted]
    total_expected = len(selected_pairs) if case_ids else unfiltered_total
    if limit is not None:
        selected_pairs = selected_pairs[:limit]

    if output_dir.exists() and not resume:
        if any(output_dir.iterdir()):
            raise ValueError(f"Output directory {output_dir} already exists and is non-empty; pass --resume or a new path")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "traces").mkdir(exist_ok=True)

    # Load prior results if resuming
    existing_results: Dict[str, Dict[str, Any]] = {}
    results_path = output_dir / "results.jsonl"
    if resume and results_path.is_file():
        for line in results_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("status") not in {"failed", "cancelled"}:
                    existing_results[r["case_id"]] = r

    from backend.app.agent.prompts import ANSWERING_PROMPT_VERSION

    hashes = _compute_code_hashes()
    dataset_sha = sha256_file(dataset_dir / "manifest.json")

    if mode == "replay":
        if not replay_dir or not (replay_dir / "manifest.json").is_file():
            raise ValueError("Replay mode requires --replay-dir with an existing manifest.json")
        rep_man = json.loads((replay_dir / "manifest.json").read_text(encoding="utf-8"))
        for k in ("prompt_version", "product_code_hash", "dataset_sha256", "track", "split"):
            cur_val = {"prompt_version": ANSWERING_PROMPT_VERSION, "product_code_hash": hashes["product_code_hash"],
                       "dataset_sha256": dataset_sha, "track": track, "split": split}[k]
            if rep_man.get(k) != cur_val:
                raise ValueError(f"Replay invariant mismatch on {k}: {rep_man.get(k)} != {cur_val}")
        # Copy recorded rows deterministically in replay mode without contacting providers
        rep_rows = [json.loads(line) for line in (replay_dir / "results.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        if limit is not None:
            rep_rows = rep_rows[:limit]
        results_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rep_rows), encoding="utf-8")
        metrics = aggregate_brd_metrics(
            rep_rows, [g for _, g in selected_pairs], None,
            track=track, mode=mode, gates_cfg=cfg["gates"], total_expected_cases=total_expected,
        )
        manifest = {
            **rep_man,
            "mode": "replay",
            "replayed_from": str(replay_dir),
            "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
        _write_run_report(output_dir, manifest, metrics)
        return {"manifest": manifest, "metrics": metrics}

    with tempfile.TemporaryDirectory(prefix="semagist-brd-run-") as tmpdir:
        db_path = Path(tmpdir) / "brd_eval.db"
        settings = _build_eval_settings(db_path, mode, cfg)
        preflight_data = _validate_preflight(provider_preflight, settings) if mode == "live" else None

        if track == "oracle":
            oracle_cache = _build_or_load_oracle_cache(
                dataset_dir, split, sources, inputs, golds, settings,
            )
        else:
            oracle_cache = None

        run_rows: List[Dict[str, Any]] = []
        cum_in, cum_out = 0, 0
        budgets = cfg.get("budgets", {})
        max_in = budgets.get("max_run_input_tokens", 10**9)
        max_out = budgets.get("max_run_output_tokens", 10**9)

        with settings_context(settings):
            try:
                _provision_isolated_owner(db_path)
                paper_id_map: Dict[str, str] = {}
                if track in {"product", "retrieval"}:
                    paper_id_map = await _seed_owner_corpus(sources, inputs, settings, mode=mode)

                with results_path.open("a" if resume else "w", encoding="utf-8") as out_fh:
                    for inp, gld in selected_pairs:
                        if inp.case_id in existing_results:
                            row = existing_results[inp.case_id]
                            run_rows.append(row)
                            cum_in += int(row.get("input_tokens", 0))
                            cum_out += int(row.get("output_tokens", 0))
                            continue

                        if cum_in >= max_in or cum_out >= max_out:
                            raise RuntimeError(f"Run-wide token budget ceiling reached (in={cum_in}, out={cum_out})")

                        if track == "oracle":
                            row, trace = await _run_track_a_case(
                                inp, gld, oracle_cache["cases"][inp.case_id], settings, sources,
                                deep_research=deep_research,
                            )
                        elif track == "product":
                            row, trace = await _run_track_b_case(inp, gld, paper_id_map, settings, deep_research=deep_research)
                        else:
                            row, trace = await _run_retrieval_diagnostic_case(inp, gld, paper_id_map, settings)

                        run_rows.append(row)
                        cum_in += int(row.get("input_tokens", 0))
                        cum_out += int(row.get("output_tokens", 0))
                        out_fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                        out_fh.flush()
                        (output_dir / "traces" / f"{inp.case_id}.json").write_text(
                            json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8",
                        )
            finally:
                await shutdown_runs()
                conn = getattr(_local, "connections", {}).pop(str(db_path), None)
                if conn:
                    # Retain isolated evaluation accounting, including seeding
                    # and failed attempts, before the temporary runtime expires.
                    import sqlite3
                    with sqlite3.connect(output_dir / 'evaluation-usage.db') as retained:
                        conn.backup(retained)
                    conn.close()

    # Load full results_path so resumed + newly run cases are both reflected cleanly
    all_rows = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    metrics = aggregate_brd_metrics(
        all_rows, [g for _, g in selected_pairs], None,
        track=track, mode=mode, gates_cfg=cfg["gates"], total_expected_cases=total_expected,
    )
    manifest = {
        "schema_version": "1",
        "rubric_version": RUBRIC_VERSION,
        "dataset_version": dataset_summary["dataset_version"],
        "dataset_sha256": dataset_sha,
        "track": track,
        "mode": mode,
        "split": split,
        "phase": phase,
        "limited": limit is not None or sentinels_only or bool(case_ids),
        "limit": limit,
        "sentinels_only": sentinels_only,
        "deep_research": bool(deep_research),
        "case_ids": list(case_ids) if case_ids else None,
        "model": settings.models.generator,
        "embedding_model": settings.retrieval.embedding_model,
        "reranker_model": settings.retrieval.reranker_model,
        "retrieval_mode": settings.retrieval.default_mode,
        "prompt_version": ANSWERING_PROMPT_VERSION,
        "config_hash": digest(cfg),
        "product_code_hash": hashes["product_code_hash"],
        "evaluator_code_hash": hashes["evaluator_code_hash"],
        "preflight_passed": bool(preflight_data and preflight_data.get("passed")) if mode == "live" else None,
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_run_report(output_dir, manifest, metrics)
    return {"manifest": manifest, "metrics": metrics}


def run_brd_evaluation(**kwargs) -> Dict[str, Any]:
    mode = kwargs.get("mode", "fixture")
    if mode in {"fixture", "replay"}:
        with block_network_sockets():
            return asyncio.run(_run_brd_async(**kwargs))
    return asyncio.run(_run_brd_async(**kwargs))


def grade_brd_run(
    run_dir: Path,
    judgments_path: Path,
    output_dir: Path,
    *,
    dataset_dir: Path = Path("research/benchmarks/brd_v1"),
    config_path: Path = Path("configs/brd_benchmark.yaml"),
) -> Dict[str, Any]:
    """Import validated source-reviewed judgments and write a new scored run directory."""
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError(f"Scored output directory {output_dir} already exists and is non-empty")
    cfg = _load_benchmark_config(config_path)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    results_rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    _, golds = load_split_records(dataset_dir, manifest["split"])
    judgments = load_and_validate_judgments(judgments_path, results_rows, golds, rubric_version=cfg["dataset"]["rubric_version"])

    golds_by_id = {g.case_id: g for g in golds}
    expected_golds = [golds_by_id[r["case_id"]] for r in results_rows]
    if manifest.get("case_ids"):
        total_expected = len(results_rows)
    elif manifest["track"] == "oracle":
        total_expected = sum(1 for g in golds if g.track_a_eligible)
    else:
        total_expected = len(golds)

    metrics = aggregate_brd_metrics(
        results_rows,
        expected_golds,
        judgments,
        track=manifest["track"],
        mode=manifest["mode"],
        gates_cfg=cfg["gates"],
        total_expected_cases=total_expected,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    scored_manifest = {
        **manifest,
        "graded_from": str(run_dir),
        "judgments_sha256": sha256_file(judgments_path),
        "scored_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    (output_dir / "manifest.json").write_text(json.dumps(scored_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "results.jsonl").write_text((run_dir / "results.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    (output_dir / "judgments.jsonl").write_text(judgments_path.read_text(encoding="utf-8"), encoding="utf-8")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_run_report(output_dir, scored_manifest, metrics)
    return {"manifest": scored_manifest, "metrics": metrics}


def compare_brd_runs(
    left_dir: Path,
    right_dir: Path,
    output_dir: Path,
    *,
    max_regression_pp: float = 2.0,
    dataset_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compare baseline (left) vs candidate (right) BRD runs under track-appropriate invariants."""
    for d in (left_dir, right_dir):
        if not (d / "manifest.json").is_file() or not (d / "results.jsonl").is_file():
            raise FileNotFoundError(f"Missing run artifacts in {d}")

    lm = json.loads((left_dir / "manifest.json").read_text(encoding="utf-8"))
    rm = json.loads((right_dir / "manifest.json").read_text(encoding="utf-8"))
    l_metrics = json.loads((left_dir / "metrics.json").read_text(encoding="utf-8"))
    r_metrics = json.loads((right_dir / "metrics.json").read_text(encoding="utf-8"))

    for key in ("dataset_sha256", "split", "track", "mode", "model", "embedding_model", "reranker_model", "rubric_version"):
        if lm.get(key) != rm.get(key):
            raise ValueError(f"Incomparable BRD runs on {key}: {lm.get(key)} != {rm.get(key)}")

    l_rows = {r["case_id"]: r for r in (json.loads(ln) for ln in (left_dir / "results.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip())}
    r_rows = {r["case_id"]: r for r in (json.loads(ln) for ln in (right_dir / "results.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip())}
    if set(l_rows.keys()) != set(r_rows.keys()):
        raise ValueError("Paired BRD comparison requires matching case IDs")

    # Track A requires identical admitted oracle view hashes across matched runs.
    view_mismatches = []
    if lm["track"] == "oracle":
        view_mismatches = [
            cid for cid in sorted(l_rows)
            if l_rows[cid].get("admitted_view_hash") != r_rows[cid].get("admitted_view_hash")
        ]
        if view_mismatches:
            raise ValueError(f"Track A admitted_view_hash mismatch across baseline/candidate: {view_mismatches[:5]}")

    l_pass = {c["case_id"]: c for c in l_metrics.get("case_outcomes", [])}
    r_pass = {c["case_id"]: c for c in r_metrics.get("case_outcomes", [])}
    improved, regressed, unchanged = [], [], []
    if l_pass and r_pass:
        for cid in sorted(l_rows):
            lp, rp = l_pass[cid]["passed"], r_pass[cid]["passed"]
            if not lp and rp:
                improved.append(cid)
            elif lp and not rp:
                regressed.append(cid)
            else:
                unchanged.append(cid)

    l_rate = l_metrics.get("pass_rate")
    r_rate = r_metrics.get("pass_rate")
    delta_pp = ((r_rate - l_rate) * 100.0) if (l_rate is not None and r_rate is not None) else None

    def _sum_field(rows_map, field):
        return sum(int(row.get(field, 0) or 0) for row in rows_map.values())

    def _active_count(rows_map):
        return sum(
            1
            for row in rows_map.values()
            if row.get("reasoning_active") or (row.get("answering_metadata") or {}).get("reasoning_active")
        )

    lang_breakdown = {}
    inputs_path = dataset_dir / f"inputs.{lm['split']}.jsonl" if dataset_dir else None
    if dataset_dir and sha256_file(dataset_dir/'manifest.json') != lm['dataset_sha256']:
        raise ValueError('Comparison dataset does not match the frozen run identity')
    if inputs_path and inputs_path.is_file() and l_pass and r_pass:
        inp_lang = {json.loads(ln)["case_id"]: json.loads(ln).get("language", "en") for ln in inputs_path.read_text(encoding="utf-8").splitlines() if ln.strip()}
        if not set(l_rows) <= set(inp_lang):
            raise ValueError('Comparison dataset is missing evaluated case IDs')
        for lang_code in sorted({inp_lang.get(cid, "en") for cid in l_rows}):
            cids = [cid for cid in l_rows if inp_lang.get(cid, "en") == lang_code]
            lang_breakdown[lang_code] = {
                "cases": len(cids),
                "left_passed": sum(1 for cid in cids if l_pass[cid]["passed"]),
                "right_passed": sum(1 for cid in cids if r_pass[cid]["passed"]),
            }

    output_dir.mkdir(parents=True, exist_ok=True)
    comparison = {
        "track": lm["track"],
        "split": lm["split"],
        "mode": lm["mode"],
        "model": lm["model"],
        "paired_cases": len(l_rows),
        "left_phase": lm.get("phase"),
        "right_phase": rm.get("phase"),
        "left_deep_research": bool(lm.get("deep_research", False)),
        "right_deep_research": bool(rm.get("deep_research", False)),
        "left_prompt_version": lm.get("prompt_version"),
        "right_prompt_version": rm.get("prompt_version"),
        "left_product_code_hash": lm.get("product_code_hash"),
        "right_product_code_hash": rm.get("product_code_hash"),
        "left_pass_rate": l_rate,
        "right_pass_rate": r_rate,
        "delta_percentage_points": round(delta_pp, 2) if delta_pp is not None else None,
        "regression_within_allowance": (delta_pp >= -max_regression_pp) if delta_pp is not None else None,
        "improved_cases": improved,
        "regressed_cases": regressed,
        "unchanged_count": len(unchanged),
        "left_all_gates_passed": l_metrics.get("all_gates_passed"),
        "right_all_gates_passed": r_metrics.get("all_gates_passed"),
        "left_input_tokens": l_metrics.get("input_tokens"),
        "right_input_tokens": r_metrics.get("input_tokens"),
        "left_output_tokens": l_metrics.get("output_tokens"),
        "right_output_tokens": r_metrics.get("output_tokens"),
        "left_reasoning_tokens": _sum_field(l_rows, "reasoning_tokens"),
        "right_reasoning_tokens": _sum_field(r_rows, "reasoning_tokens"),
        "left_reasoning_active_cases": _active_count(l_rows),
        "right_reasoning_active_cases": _active_count(r_rows),
        "left_p50_latency_s": l_metrics.get("p50_latency_s"),
        "right_p50_latency_s": r_metrics.get("p50_latency_s"),
        "left_p95_latency_s": l_metrics.get("p95_latency_s"),
        "right_p95_latency_s": r_metrics.get("p95_latency_s"),
        "language_breakdown": lang_breakdown,
    }
    (output_dir / "comparison.json").write_text(json.dumps(comparison, ensure_ascii=False, indent=2), encoding="utf-8")
    return comparison
