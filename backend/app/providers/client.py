"""Unified AI provider client for chat, embeddings, and reranking.

Uses API_URL, API_KEY, CHAT_MODEL, EMBEDDING_MODEL, and RERANKER_MODEL from
environment configuration. Maintains a persistent connection pool per running
event loop while remaining compatible with test-time httpx.AsyncClient monkeypatching.
"""

from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, List, Optional, Tuple
import asyncio
import hashlib
import inspect
import json
import logging
import re
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import httpx
import numpy as np
from json_repair import loads as load_repaired_json

from backend.app.agent.schemas import AnswerBlock, MemoryCandidate
from backend.app.core.config import get_settings

_ORIGINAL_HTTPX_ASYNC_CLIENT = httpx.AsyncClient
_LOOP_CLIENTS: Dict[int, httpx.AsyncClient] = {}

_tracking_context: ContextVar[Optional[Dict[str, Optional[str]]]] = ContextVar(
    "provider_tracking_context", default=None
)


@asynccontextmanager
async def _provider_http_client(timeout: httpx.Timeout | float):
    """Yield a pooled AsyncClient in production, or an ephemeral client when monkeypatched."""
    if httpx.AsyncClient is not _ORIGINAL_HTTPX_ASYNC_CLIENT:
        async with httpx.AsyncClient(timeout=timeout) as client:
            yield client
        return

    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    client = _LOOP_CLIENTS.get(loop_id)
    pool_read_timeout = float(timeout.read if isinstance(timeout, httpx.Timeout) else timeout)
    if client is None or client.is_closed:
        capacity = get_settings().capacity
        client = _ORIGINAL_HTTPX_ASYNC_CLIENT(
            timeout=httpx.Timeout(max(180.0, pool_read_timeout), connect=10.0, pool=capacity.provider_pool_timeout_seconds),
            limits=httpx.Limits(max_connections=capacity.provider_connections,
                                max_keepalive_connections=capacity.provider_keepalive_connections, keepalive_expiry=60.0),
        )
        _LOOP_CLIENTS[loop_id] = client
    yield client


async def close_provider_clients() -> None:
    """Close any pooled HTTP clients on application shutdown."""
    clients = list(_LOOP_CLIENTS.values())
    _LOOP_CLIENTS.clear()
    for client in clients:
        if not client.is_closed:
            await client.aclose()


@contextmanager
def provider_tracking_scope(owner_id: Optional[str], request_id: Optional[str], run_id: Optional[str] = None):
    """Attach owner/run/request tracking metadata for retrieval usage recording."""
    token = _tracking_context.set({"owner_id": owner_id, "request_id": request_id, "run_id": run_id})
    try:
        yield
    finally:
        _tracking_context.reset(token)


_operation_usage = ContextVar("provider_operation_usage", default=None)


def track_operation(operation):
    """Reserve before dispatch; every physical attempt has a durable deterministic ID."""
    from functools import wraps

    def decorate(function):
        @wraps(function)
        async def tracked(self, *args, **kwargs):
            ctx = _tracking_context.get() or {}
            owner_id = getattr(self, 'owner_id', None) or ctx.get('owner_id')
            request_id = getattr(self, 'request_id', None) or ctx.get('request_id')
            run_id = getattr(self, 'run_id', None) or ctx.get('run_id')
            settings = get_settings()
            is_mock = kwargs.get('mock')
            if is_mock is None:
                is_mock = settings.mock_providers if self.mock is None else self.mock
            chat = operation in {'chat', 'vision'}
            stage = 'vision' if operation == 'vision' else ('stream' if function.__name__ == 'stream_markdown' else getattr(self,'expected_stage','chat')) if chat else operation
            if stage == 'scope':
                stage = 'research_scope'
            model = (kwargs.get('model') or (args[0] if args else settings.models.generator)) if chat else (self.embedding_model if operation=='embedding' else self.reranker_model)
            if chat:
                messages = kwargs.get('messages') or (args[1] if len(args)>1 else [])
                from backend.app.agent.model_router import estimate_input_tokens
                estimate = estimate_input_tokens(messages,kwargs.get('tools'))
                # estimate_input_tokens already uses a conservative ~3 bytes/token bound.
                input_bound = estimate + 512
                output_bound = int(kwargs.get('max_tokens') or getattr(self,'max_tokens',settings.limits.max_final_answer_tokens))
                payload = [messages,kwargs.get('tools'),output_bound,bool(kwargs.get('enable_reasoning', False))]
            else:
                texts = (args[0] if args else kwargs.get('texts',[])) if operation=='embedding' else [args[0] if args else kwargs.get('query','')] + list(args[1] if len(args)>1 else kwargs.get('documents',[]))
                prefix = kwargs.get('prefix','passage: ') if operation=='embedding' else ''
                payload = [texts,prefix]
                byte_len = sum(len((prefix+text).encode()) for text in texts)
                estimate,output_bound = max(1,(byte_len+3)//4),0
                input_bound = max(1,(byte_len+2)//3)+128
            logical = hashlib.sha256(json.dumps([stage,model,payload],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            scope = request_id or run_id or 'standalone'
            operation_key = f'{scope}:{stage}:{logical}'
            hold = None
            dispatched = False
            entered_function = False
            row = dict(operation=stage,model=model,input_tokens=estimate,usage_estimated=True,status='running',error_type=None)
            if not chat:
                self.operations.append(row)
            started = time.monotonic()
            usage_token = _operation_usage.set(None)
            result = error = None
            try:
                if owner_id and not is_mock:
                    if not self.base_url or not self.api_key or not model:
                        failure = RuntimeError('Research service is not configured')
                        failure.admission_denied = True
                        raise failure
                    allowed_model = settings.models.vision if operation == 'vision' else settings.models.generator
                    if chat and allowed_model and model != allowed_model:
                        failure = ValueError('Unsupported research operation')
                        failure.admission_denied = True
                        raise failure
                    from backend.app.credits import reserve_hold, mark_dispatched, release_hold, settle_hold
                    cancel_event = threading.Event()
                    # SQLite work cannot monopolize the event loop during busy waits;
                    # shield thread reservation/dispatch so cancellations recover and release cleanly.
                    reserve_task = asyncio.create_task(asyncio.to_thread(
                        reserve_hold,owner_id,operation_key,model,input_bound,output_bound,
                        new_attempt=True,cancel_event=cancel_event))
                    reserve_cleaned = False
                    def _release_reserved(task):
                        nonlocal reserve_cleaned
                        if reserve_cleaned or task.cancelled():
                            return
                        reserve_cleaned = True
                        try:
                            reserved = task.result()
                        except BaseException:
                            return
                        if reserved:
                            try:
                                release_hold(reserved['hold_id'])
                            except Exception:
                                logging.getLogger(__name__).exception(
                                    'Failed to release cancelled reservation %s', reserved['hold_id'])
                    try:
                        hold = await asyncio.shield(reserve_task)
                    except BaseException:
                        cancel_event.set()
                        if not reserve_task.done():
                            reserve_task.add_done_callback(_release_reserved)
                            try:
                                await asyncio.shield(reserve_task)
                            except BaseException:
                                pass
                        if reserve_task.done():
                            _release_reserved(reserve_task)
                        raise
                    if hold is None:
                        raise asyncio.CancelledError()

                    hold_id = hold['hold_id']
                    mark_task = asyncio.create_task(asyncio.to_thread(
                        mark_dispatched,hold_id,cancel_event=cancel_event))
                    mark_cleaned = False
                    def _cleanup_pre_call(task, hid=hold_id):
                        nonlocal mark_cleaned
                        if mark_cleaned or task.cancelled():
                            return
                        mark_cleaned = True
                        try:
                            marked = bool(task.result())
                        except BaseException:
                            marked = False
                        try:
                            if marked:
                                settle_hold(hid, 0, 0)
                            else:
                                release_hold(hid)
                        except Exception:
                            logging.getLogger(__name__).exception(
                                'Failed to clean up pre-call hold %s (marked=%s)', hid, marked)
                    try:
                        dispatched = bool(await asyncio.shield(mark_task))
                    except BaseException:
                        cancel_event.set()
                        hold = None
                        if not mark_task.done():
                            mark_task.add_done_callback(_cleanup_pre_call)
                            try:
                                await asyncio.shield(mark_task)
                            except BaseException:
                                pass
                        if mark_task.done():
                            _cleanup_pre_call(mark_task)
                        raise
                    if not dispatched:
                        hold = None
                        _cleanup_pre_call(mark_task)
                        raise asyncio.CancelledError()
                entered_function = True
                result = await function(self,*args,**kwargs)
                return result
            except BaseException as exc:
                error = exc
                if hold:
                    exc.billing_attempt_id = hold['hold_id']
                elif owner_id and not is_mock and not entered_function:
                    exc.admission_denied = True
                raise
            finally:
                observed = ((result.get('usage_details') or result.get('usage') or {}) if chat and isinstance(result,dict) else _operation_usage.get() or {})
                if error is not None and getattr(error,'usage',None):
                    observed = error.usage
                row['elapsed_seconds'] = time.monotonic()-started
                row['latency_ms'] = round(row['elapsed_seconds']*1000,2)
                row['input_tokens'] = max(0,int(observed.get('input_tokens',estimate)))
                row['output_tokens'] = max(0,int(observed.get('output_tokens',0)))
                row['usage_estimated'] = bool(observed.get('usage_estimated',not bool(observed)))
                row['status'] = ('success_estimated' if row['usage_estimated'] else 'success') if error is None else 'failed_or_cancelled'
                row['error_type'] = type(error).__name__ if error else None
                _operation_usage.reset(usage_token)
                if hold:
                    from backend.app.telemetry.usage import record_usage
                    # No counters after timeout/cancellation: retain the reservation
                    # for reconciliation instead of inventing a final debit.
                    uncertain = not observed or bool(observed.get('usage_estimated',False))
                    if uncertain:
                        row['input_tokens'],row['output_tokens'] = input_bound,output_bound
                        row['usage_estimated'] = True
                    try:
                        # Synchronous by design: cancellation cannot interrupt the
                        # atomic persistence/settlement transaction once dispatch occurred.
                        record_usage(owner_id=owner_id,run_id=run_id,request_id=request_id or run_id,
                            operation=stage,provider='default',model=model,input_tokens=row['input_tokens'],
                            output_tokens=row['output_tokens'],cached_tokens=int(observed.get('cached_tokens',0)),
                            reasoning_tokens=int(observed.get('reasoning_tokens',0)),latency_ms=row['latency_ms'],
                            status=row['status'],usage_is_estimated=row['usage_estimated'],error_type=row['error_type'],
                            idempotency_key='funded:'+hold['hold_id'],auto_price=True,
                            billing_attempt_id=hold['hold_id'],settlement_uncertain=uncertain,
                            provider_endpoint=self.base_url if not is_mock else None,
                            returned_model=(result.get('returned_model') if isinstance(result,dict) else None) or getattr(error,'returned_model',None))
                    except Exception as ledger_error:
                        # Keep the durable dispatched hold; never silently lose a charge.
                        if error is None:
                            failure = RuntimeError('Usage reconciliation is required')
                            failure.billing_attempt_id = hold['hold_id']
                            raise failure from ledger_error
                    if isinstance(result,dict):
                        result['billing_attempt_id'] = hold['hold_id']
                elif is_mock and owner_id and not chat and not getattr(error,'admission_denied',False):
                    from backend.app.telemetry.usage import record_usage
                    # Offline fixtures retain telemetry but never create wallet debits.
                    ordinal = len(self.operations)
                    record_usage(owner_id,stage,'default',model,input_tokens=row['input_tokens'],
                        output_tokens=0,latency_ms=row['latency_ms'],status=row['status'],
                        usage_is_estimated=row['usage_estimated'],error_type=row['error_type'],
                        idempotency_key=f'mock:{operation_key}:{ordinal}',auto_price=True)
        return tracked
    return decorate


def _normalize_base_url(api_url: str) -> str:
    raw = (api_url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    base_path = parts.path.rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1/embeddings", "/embeddings", "/v1/rerank", "/rerank"):
        if base_path.endswith(suffix):
            base_path = base_path[: -len(suffix)]
            break
    base_path = base_path.removesuffix("/v1")
    return urlunsplit((parts.scheme, parts.netloc, base_path, "", "")).rstrip("/")


class RetrievalClient:
    """Embedding and reranking client sharing API_URL and API_KEY."""

    def __init__(
        self,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        settings=None,
        mock=None,
        owner_id: Optional[str] = None,
        request_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ):
        settings = settings or get_settings()
        self.mock = mock
        self.operations: List[Dict[str, Any]] = []
        self.owner_id = owner_id
        self.request_id = request_id
        self.run_id = run_id
        self._last_operation_usage: Optional[Dict[str, Any]] = None
        self.api_url = api_url if api_url is not None else settings.api_url
        self.api_key = api_key if api_key is not None else settings.api_key
        self.base_url = _normalize_base_url(self.api_url)
        self.embedding_url = f"{self.base_url}/v1/embeddings" if self.base_url else ""
        self.rerank_url = f"{self.base_url}/v1/rerank" if self.base_url else ""
        self.embedding_model = settings.retrieval.embedding_model
        self.reranker_model = settings.retrieval.reranker_model

    def _generate_deterministic_vector(self, text: str, dim: int = 1024) -> List[float]:
        """Generate deterministic pseudo-embedding vector for offline tests without network."""
        hasher = hashlib.sha256(text.encode("utf-8"))
        seed = int.from_bytes(hasher.digest()[:4], "big")
        rng = np.random.default_rng(seed)
        vec = rng.standard_normal(dim)
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        return vec.tolist()

    @track_operation("embedding")
    async def get_embeddings(
        self,
        texts: List[str],
        prefix: str = "passage: ",
        mock: Optional[bool] = None,
    ) -> List[List[float]]:
        """Fetch embeddings for a batch of strings, applying the configured prefix."""
        prefixed = [f"{prefix}{t}" if not t.startswith(prefix) else t for t in texts]

        is_mock = (get_settings().mock_providers if self.mock is None else self.mock) if mock is None else mock
        if not is_mock and (not self.base_url or not self.api_key):
            raise RuntimeError("API_URL and API_KEY not configured for live embeddings")
        if not is_mock and not self.embedding_model:
            raise RuntimeError("EMBEDDING_MODEL not configured for live embeddings")

        if is_mock:
            return [self._generate_deterministic_vector(t, dim=1024) for t in prefixed]

        async with _provider_http_client(httpx.Timeout(20.0, connect=10.0)) as client:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            body = {
                "model": self.embedding_model,
                "input": prefixed,
            }
            res = await client.post(self.embedding_url, json=body, headers=headers,
                                    timeout=httpx.Timeout(20.0, pool=get_settings().capacity.provider_pool_timeout_seconds))
            res.raise_for_status()
            data = res.json()
            prompt_tokens = _extract_retrieval_input_tokens(data)
            if prompt_tokens > 0:
                _operation_usage.set({"input_tokens": prompt_tokens, "usage_estimated": False})
            items = data.get("data", [])
            items.sort(key=lambda x: x.get("index", 0))
            vectors = [item["embedding"] for item in items]
            if len(vectors) != len(texts) or any(len(v) != 1024 or not all(np.isfinite(x) for x in v) for v in vectors):
                raise ValueError("Malformed embedding response")
            return vectors

    @track_operation("rerank")
    async def rerank(
        self,
        query: str,
        documents: List[str],
        mock: Optional[bool] = None,
    ) -> List[Tuple[int, float]]:
        """Rerank documents against query. Returns list of (doc_index, score)."""
        is_mock = (get_settings().mock_providers if self.mock is None else self.mock) if mock is None else mock
        if not is_mock and (not self.base_url or not self.api_key):
            raise RuntimeError("API_URL and API_KEY not configured for live reranking")
        if not is_mock and not self.reranker_model:
            raise RuntimeError("RERANKER_MODEL not configured for live reranking")

        if is_mock:
            results = []
            q_words = set(query.lower().split())
            for idx, doc in enumerate(documents):
                d_words = set(doc.lower().split())
                overlap = len(q_words.intersection(d_words))
                score = float(overlap / max(1, len(q_words)))
                results.append((idx, score))
            results.sort(key=lambda x: (-x[1], x[0]))
            return results

        async with _provider_http_client(httpx.Timeout(20.0, connect=10.0)) as client:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            body = {
                "model": self.reranker_model,
                "query": query,
                "documents": documents,
            }
            res = await client.post(self.rerank_url, json=body, headers=headers,
                                    timeout=httpx.Timeout(20.0, pool=get_settings().capacity.provider_pool_timeout_seconds))
            res.raise_for_status()
            data = res.json()
            prompt_tokens = _extract_retrieval_input_tokens(data)
            if prompt_tokens > 0:
                _operation_usage.set({"input_tokens": prompt_tokens, "usage_estimated": False})
            results = data.get("results", [])
            scores = [(r["index"], float(r["relevance_score"])) for r in results]
            if not scores or len({i for i, _ in scores}) != len(scores) or any(
                not 0 <= i < len(documents) or not np.isfinite(v) for i, v in scores
            ):
                raise ValueError("Malformed rerank response")
            return sorted(scores, key=lambda x: -x[1])


def _extract_retrieval_input_tokens(data: Any) -> int:
    """Extract provider-reported input tokens from embedding and rerank responses."""
    if not isinstance(data, dict):
        return 0
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    for key in ("prompt_tokens", "input_tokens", "total_tokens"):
        val = usage.get(key)
        if val is not None and int(val or 0) > 0:
            return int(val)
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    for section_key in ("tokens", "billed_units"):
        section = meta.get(section_key) if isinstance(meta.get(section_key), dict) else {}
        for key in ("input_tokens", "prompt_tokens", "total_tokens"):
            val = section.get(key)
            if val is not None and int(val or 0) > 0:
                return int(val)
    return 0


def _extract_usage_details(raw_usage: Any) -> Dict[str, Any]:
    usage = raw_usage if isinstance(raw_usage, dict) else {}

    def _detail_int(detail_keys: tuple[str, ...], fields: tuple[str, ...]) -> int:
        for key in detail_keys:
            details = usage.get(key)
            if isinstance(details, dict):
                for field in fields:
                    if details.get(field) is not None:
                        return int(details[field] or 0)
        for field in fields:
            if usage.get(field) is not None:
                return int(usage[field] or 0)
        return 0

    raw_prompt = usage.get("prompt_tokens") if usage.get("prompt_tokens") is not None else usage.get("input_tokens")
    if raw_prompt is None and (
        usage.get("prompt_cache_hit_tokens") is not None or usage.get("prompt_cache_miss_tokens") is not None
    ):
        raw_prompt = int(usage.get("prompt_cache_hit_tokens") or 0) + int(usage.get("prompt_cache_miss_tokens") or 0)
    prompt_tokens = max(0, int(raw_prompt or 0))
    completion_tokens = max(0, int(usage.get("completion_tokens") or usage.get("output_tokens") or 0))
    cached_tokens = _detail_int(
        ("prompt_tokens_details", "input_tokens_details"),
        ("cached_tokens", "cache_read_input_tokens", "cached_input_tokens", "prompt_cache_hit_tokens"),
    )
    reasoning_tokens = _detail_int(
        ("completion_tokens_details", "output_tokens_details"),
        ("reasoning_tokens", "thinking_tokens"),
    )
    return {
        "input_tokens": prompt_tokens,
        "output_tokens": completion_tokens,
        "cached_tokens": min(max(0, cached_tokens), max(0, prompt_tokens)),
        "reasoning_tokens": min(max(0, reasoning_tokens), max(0, completion_tokens)),
    }


def extract_partial_answer_text(raw: str) -> str:
    """Extract incremental text from partially streamed answer_blocks JSON or plain text."""
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned)

    cleaned = re.sub(r"<reasoning>[\s\S]*?</reasoning>", "", cleaned)
    cleaned = re.sub(r"<thought>[\s\S]*?</thought>", "", cleaned)
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", cleaned)

    matches = []
    for match in re.finditer(r"\"text\"\s*:\s*\"((?:[^\"\\]|\\.)*)(\"|$)", cleaned):
        escaped_str = match.group(1)
        try:
            decoded = json.loads(f'"{escaped_str}"')
        except Exception:
            decoded = escaped_str.replace("\\n", "\n").replace('\\"', '"')
        if decoded:
            matches.append(decoded)

    if matches:
        return "\n\n".join(matches)

    lower = cleaned.lower()
    if (
        cleaned.startswith("{")
        or cleaned.startswith("[")
        or '"answer_blocks"' in lower
        or '"tool_calls"' in lower
        or '"function"' in lower
        or '"arguments"' in lower
    ):
        return ""

    return cleaned


def repair_math_json(raw):
    """Escape odd TeX backslashes inside math, preserving valid JSON escapes."""
    def value(match):
        def math(part):
            return re.sub(
                r'(?<!\\)((?:\\\\)*)\\(?=[A-Za-z]{2,}|[()\[\]{}_|,%&#;:! ])',
                lambda slash: slash[1] + '\\\\',
                part[0],
            )
        text = re.sub(
            r'\\{1,2}\([\s\S]*?\\{1,2}\)|\\{1,2}\[[\s\S]*?\\{1,2}\]|\$\$[\s\S]*?\$\$|\$[^$]+\$',
            math,
            match[1],
        )
        # Double any remaining invalid JSON escape outside $...$ (e.g. \alpha, \%, \_).
        text = re.sub(r'(?<!\\)((?:\\\\)*)\\(?![bfnrt"/\\]|u[0-9a-fA-F]{4})', lambda slash: slash[1] + '\\\\', text)
        return '"' + text + '"'
    return re.sub(r'"((?:\\.|[^"\\])*)"', value, raw)


def parse_response_content(content, expected_stage=None, bindings=None):
    if expected_stage in {"draft0", "audit0", "correction1", "audit1"}:
        return parse_stage_content(content, expected_stage, bindings=bindings)
    cleaned = (content or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        fence = re.search(r'\x60{3}(?:json)?\s*(\{[\s\S]*\})\s*\x60{3}', cleaned)
        if fence:
            cleaned = fence[1]
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as error:
            if error.msg.startswith('Invalid \\escape'):
                cleaned = repair_math_json(cleaned)
            parsed = load_repaired_json(cleaned)
            records = re.findall(r'\{\s*"text"\s*:\s*"([\s\S]*?)"\s*,\s*"evidence_ids"\s*:\s*(\[[\s\S]*?\])\s*\}', cleaned)
            if records and isinstance(parsed, dict):
                blocks = []
                for raw_text, raw_ids in records:
                    quoted = re.sub(r'(?<!\\)((?:\\\\)*)"', lambda match: match[1] + '\\"', raw_text)
                    try:
                        text = json.loads('"' + quoted + '"')
                    except json.JSONDecodeError:
                        text = json.loads(repair_math_json('"' + quoted + '"'))
                    blocks.append({"text": text, "evidence_ids": json.loads(raw_ids)})
                parsed["answer_blocks"] = blocks
                follow = re.search(r'"follow_ups"\s*:\s*(\[[\s\S]*?\])\s*(?:,\s*"limitations"|})', cleaned)
                if follow:
                    parsed["follow_ups"] = load_repaired_json(follow[1])
        if not isinstance(parsed, dict) or not any(key in parsed for key in ("answer_blocks", "research_plan")):
            raise ValueError("Missing structured research response")
        blocks = []
        for raw_block in parsed.get("answer_blocks", []):
            block = AnswerBlock(**raw_block)
            if re.search(r'(?<!\\)\\\\(?:[([]|frac\b|alpha\b|theta\b|sum\b)', block.text):
                escapes = {"\\": "\\", "n": "\n", "r": "\r", "t": "\t", '"': '"'}
                block.text = re.sub(r'\\([\\nrt"])', lambda match: escapes[match[1]], block.text)
            if r"\n\n" in block.text:
                pieces = re.split(r'(```[\s\S]*?```|`[^`]*`)', block.text)
                block.text = "".join(
                    part if part.startswith('`') else part.replace(r"\n", "\n")
                    for part in pieces
                )
            blocks.append(block)
        memories = []
        candidates = parsed.get('memory_candidates')
        for item in (candidates if isinstance(candidates, list) else [])[:3]:
            try:
                memories.append(MemoryCandidate.model_validate(item))
            except (ValueError, TypeError):
                continue
        return {
            "answer_blocks": blocks,
            "memory_candidates": memories,
            "research_plan": parsed.get("research_plan"),
            "follow_ups": [q.strip() for q in parsed.get("follow_ups", []) if isinstance(q, str) and 0 < len(q.strip()) <= 240][:3],
            "limitations": parsed.get("limitations") if isinstance(parsed.get("limitations"), str) else None,
        }
    except (ValueError, TypeError, AttributeError):
        raise RuntimeError("Malformed JSON output from research provider")


def message_text(message):
    content = message.get("content") or ""
    return "\n".join(part.get("text", "") for part in content if part.get("type") == "text") if isinstance(content, list) else content


class StagePayloadError(RuntimeError):
    def __init__(self, message, usage, finish_reason, returned_model=None, *, reasoning_enabled: bool = False, reasoning_content_present: bool = False, visible_output=None):
        super().__init__(message)
        self.usage, self.finish_reason, self.returned_model = usage, finish_reason, returned_model
        self.reasoning_enabled = bool(reasoning_enabled)
        self.reasoning_content_present = bool(reasoning_content_present)
        # A successful stop with no visible bytes is a provider protocol anomaly,
        # distinct from a nonempty response that violates our stage contract.
        if finish_reason == 'stop' and isinstance(visible_output, str) and not visible_output.strip():
            self.error_type = 'provider_empty_response'
        if visible_output is not None:
            cleaned = _strip_reasoning_tags(visible_output)
            self.visible_output = re.sub(r'<(?:think|thought|reasoning)\b[\s\S]*$', '', cleaned)[:32768]


def _build_thinking_payload(
    enable_reasoning: bool = False,
    reasoning_effort: Optional[str] = None,
    reasoning_budget_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    """Build gateway-verified thinking control without conflicting enable/disable flags."""
    if not enable_reasoning:
        return {"chat_template_kwargs": {"enable_thinking": False}}
    thinking: Dict[str, Any] = {"type": "enabled"}
    if reasoning_budget_tokens is not None and int(reasoning_budget_tokens) > 0:
        thinking["budget_tokens"] = int(reasoning_budget_tokens)
    return {
        "thinking": thinking,
        "reasoning_effort": reasoning_effort or "high",
    }


def canonical_proposal_bases(draft):
    """Flatten explicit proposal dependencies to their existing factual roots."""
    if not isinstance(draft, dict) or not isinstance(draft.get('claims'), list):
        return draft
    claims = draft['claims']
    lookup = {c.get('claim_id'): c for c in claims if isinstance(c, dict)}
    if len(lookup) != len(claims):
        return draft
    findings = [c for c in claims if isinstance(c, dict) and c.get('kind', 'finding') == 'finding' and c.get('claim_id')]

    def roots(claim_id, path):
        if claim_id not in lookup or claim_id in path:
            raise ValueError('Unknown or cyclic proposal basis')
        claim = lookup[claim_id]
        if claim.get('kind', 'finding') == 'finding':
            return [claim_id]
        basis_ids = claim.get('basis_claim_ids')
        if not basis_ids and findings:
            claim_eids = set(claim.get('evidence_ids') or [])
            overlap = [f['claim_id'] for f in findings if claim_eids & set(f.get('evidence_ids') or [])]
            basis_ids = (overlap or [f['claim_id'] for f in findings])[:4]
        if not basis_ids:
            raise ValueError('Proposal has no declared factual basis')
        return list(dict.fromkeys(root for dep in basis_ids for root in roots(dep, path | {claim_id})))

    result = [
        {**claim, 'basis_claim_ids': roots(claim['claim_id'], set()) if claim.get('kind') == 'proposal' else []}
        for claim in claims
    ]
    return {**draft, 'claims': result}


def parse_stage_content(content, stage, bindings=None):
    """Strict typed decoding: syntax repair cannot invent semantic records."""
    from backend.app.agent.schemas import DraftAnswer, VerificationReport
    cleaned = re.sub(r'^\s*<think>.*?</think>\s*', '', (content or "").strip(), flags=re.DOTALL)
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        try:
            payload = json.loads(cleaned)
        except json.JSONDecodeError:
            repaired = repair_math_json(cleaned)
            try:
                payload = json.loads(repaired, strict=False)
            except json.JSONDecodeError:
                start_idx, end_idx = repaired.find('{'), repaired.rfind('}')
                if start_idx != -1 and end_idx > start_idx and (start_idx > 0 or end_idx < len(repaired) - 1):
                    payload = json.loads(repaired[start_idx : end_idx + 1], strict=False)
                else:
                    raise
        key, schema = ("verification_report", VerificationReport) if stage.startswith("audit") else ("answer_draft", DraftAnswer)
        if not isinstance(payload, dict) or set(payload) != {key}:
            raise ValueError("Unexpected stage envelope")
        if key == 'answer_draft':
            draft_obj = canonical_proposal_bases(payload[key])
            if isinstance(draft_obj, dict) and isinstance(draft_obj.get('follow_ups'), list):
                draft_obj['follow_ups'] = [
                    q.strip() for q in draft_obj['follow_ups'] if isinstance(q, str) and len(q.strip()) >= 8
                ][:3]
            payload[key] = draft_obj
        if key == 'verification_report' and isinstance(payload[key], dict):
            report = payload[key]
            selections = (bindings or {}).get('quote_refs', {})
            for record in [*report.get('claims', []), *report.get('aspects', [])]:
                if isinstance(record, dict) and 'quote_refs' in record:
                    refs = record.pop('quote_refs')
                    if (not isinstance(refs,list) or len(refs)>8 or 'quotes' in record
                            or any(not isinstance(ref,str) or ref not in selections for ref in refs)):
                        raise ValueError('Unknown, conflicting or unbound audit quote references')
                    record['quotes'] = [dict(selections[ref]) for ref in refs]
            for claim in report.get('claims', []) if isinstance(report.get('claims'), list) else []:
                if isinstance(claim, dict) and 'aspect_ids' not in claim:
                    claim['aspect_ids'] = [
                        aspect['aspect_id']
                        for aspect in report.get('aspects', [])
                        if isinstance(aspect, dict)
                        and isinstance(aspect.get('claim_ids'), list)
                        and claim.get('claim_id') in aspect['claim_ids']
                        and 'aspect_id' in aspect
                    ]
        if bindings and key == "verification_report":
            for field in ("draft_hash", "context_hash"):
                if field in payload[key] and payload[key][field] != bindings[field]:
                    raise ValueError("Report binding does not match this stage")
                payload[key][field] = bindings[field]
        return {key: schema.model_validate(payload[key])}
    except (ValueError, TypeError) as err:
        raise RuntimeError("Malformed typed stage JSON") from err


def stage_response_format(stage):
    """Constrain the wire envelope at generation, retaining strict local decoding.

    Audit hashes are bound by the server after decoding, never generated by the
    model. A JSON-object hint alone cannot enforce the stage-specific envelope.
    """
    if stage not in {'draft0', 'audit0', 'correction1', 'audit1', 'scope'}:
        return {'type': 'json_object'}
    key = 'research_plan' if stage == 'scope' else 'verification_report' if stage.startswith('audit') else 'answer_draft'
    # Enforce the envelope on the wire. Rich per-character/union grammars on
    # the live gateway caused repeated TeX and truncated strings (see probes).
    # The complete strict Pydantic record, exact quote IDs and hashes are still
    # validated locally; a malformed or unbound inner record is never accepted.
    schema = {'type':'object','properties':{key:{'type':'object'}},
              'required':[key],'additionalProperties':False}
    if stage in {'draft0', 'correction1'}:
        # Match local cardinality before generation. An envelope-only grammar
        # allowed 11+ citations per claim, discarding otherwise usable answers.
        # Keep TeX strings unconstrained here; local validation still enforces
        # text lengths, source membership and proposal dependencies.
        string = {'type': 'string'}
        def record(properties):
            return {'type': 'object', 'properties': properties,
                    'required': list(properties), 'additionalProperties': False}
        def array(items, maximum):
            return {'type': 'array', 'maxItems': maximum, 'items': items}
        claim = record({'claim_id': string, 'text': string,
            'evidence_ids': array(string, 10),
            'kind': {'type': 'string', 'enum': ['finding', 'derivation', 'proposal']},
            'basis_claim_ids': array(string, 8)})
        memory = record({'kind': {'type': 'string', 'enum': ['user_context', 'paper_knowledge']},
                         'quote': string, 'evidence_id': string})
        schema['properties'][key] = record({'claims': array(claim, 16),
            'disposition': {'type': 'string', 'enum': ['answered', 'partial', 'abstained']},
            'memory_candidates': array(memory, 3), 'follow_ups': array(string, 3)})
    if stage.startswith('audit'):
        # The gateway treats declared object properties as its complete
        # vocabulary. Supply the full flat audit record, using ID selections
        # rather than TeX quotations, refs, nullable unions or string patterns.
        string = {'type':'string'}
        def record(properties):
            return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
        def array(items, maximum):
            return {'type':'array','maxItems':maximum,'items':items}
        aspect = record({'aspect_id':string,'text':string,
            'evidence_sufficiency':{'type':'string','enum':['sufficient','insufficient']},
            'answer_coverage':{'type':'string','enum':['complete','partial','missing']},
            'claim_ids':array(string,12),'quote_refs':array(string,8),'missing_detail':string})
        claim = record({'claim_id':string,'verdict':{'type':'string','enum':['supported','contradicted','not_enough_evidence']},
            'quote_refs':array(string,8),'justification':string})
        query = record({'query_id':string,'query':string,'target_aspect_ids':array(string,6),'target_claim_ids':array(string,12)})
        schema['properties'][key] = record({'schema_version':{'type':'string','enum':['1']},
            'aspects':array(aspect,6),'claims':array(claim,16),
            'recovery_queries':array(query,0 if stage == 'audit1' else 2)})
    return {'type': 'json_schema', 'json_schema': {'name': 'semagist_' + key, 'schema': schema, 'strict': True}}



def mock_answering_stage(stage, payload):
    """Extractive fixtures only. Never marks arbitrary generated claims supported."""
    from backend.app.agent.schemas import DraftAnswer, VerificationReport
    spans = payload['view']['spans']
    if not stage.startswith('audit'):
        claims = [
            dict(claim_id=f'c{i+1}', text=span['text'][:400], evidence_ids=[span['parent_passage_id']])
            for i, span in enumerate(spans[:2])
        ]
        result = {'answer_draft': DraftAnswer(claims=claims, disposition='answered' if claims else 'abstained')}
    else:
        assessments = []
        for claim in payload['draft']['claims']:
            span = next(
                (s for s in spans if claim['text'] in s['text'] and s['parent_passage_id'] in claim['evidence_ids']),
                None,
            )
            quotes = [] if span is None else [dict(
                passage_id=span['parent_passage_id'],
                span_id=span['span_id'],
                quote=claim['text'],
                start=span['text'].index(claim['text']),
                end=span['text'].index(claim['text']) + len(claim['text']),
            )]
            assessments.append(dict(
                claim_id=claim['claim_id'],
                verdict='supported' if span else 'not_enough_evidence',
                aspect_ids=['a1'],
                quotes=quotes,
            ))
        supported = [c['claim_id'] for c in assessments if c['verdict'] == 'supported']
        aspects = payload.get('frozen_aspects') or [dict(aspect_id='a1', text=payload['question'][:512])]
        result = {
            'verification_report': VerificationReport(
                draft_hash=payload['draft_hash'],
                context_hash=payload['view']['context_hash'],
                aspects=[
                    dict(
                        **a,
                        evidence_sufficiency='sufficient' if supported else 'insufficient',
                        answer_coverage='complete' if supported else 'missing',
                        claim_ids=supported,
                        quotes=[q for c in assessments for q in c['quotes']][:8],
                    )
                    for a in aspects
                ],
                claims=assessments,
            )
        }
    return {
        **result,
        'usage': {'input_tokens': 300, 'output_tokens': 200},
        'finish_reason': 'stop',
        'returned_model': 'fixture-extractive',
    }


def _visible_stream_prefix(cleaned: str) -> str:
    """Strip trailing <follow_ups> / <answer_meta> tags and any partial opening tag prefix."""
    tags = ("<answer_meta>", "<follow_ups>")
    cut = len(cleaned)
    for tag in tags:
        idx = cleaned.find(tag)
        if idx != -1 and idx < cut:
            cut = idx
    visible = cleaned[:cut]
    if cut == len(cleaned):
        tail_lt = visible.rfind("<")
        if tail_lt != -1 and any(tag.startswith(visible[tail_lt:]) for tag in tags):
            visible = visible[:tail_lt]
    return visible


def _strip_reasoning_tags(text: str) -> str:
    # Streaming tags can cross arbitrary provider chunks. Never publish an
    # open reasoning block while waiting for its closing tag.
    cleaned = re.sub(r'<(reasoning|thought|think)\b[^>]*>[\s\S]*?(?:</\1\s*>|$)', '', text, flags=re.I)
    tail = cleaned.rfind('<')
    if tail >= 0 and any(tag.startswith(cleaned[tail:].lower()) for tag in ('<reasoning>', '<thought>', '<think>')):
        cleaned = cleaned[:tail]
    return cleaned


class LLMClient:
    """Call the configured chat completion model directly using shared API_URL/API_KEY."""

    def __init__(self, api_url: Optional[str] = None, api_key: Optional[str] = None, mock: Optional[bool] = None):
        settings = get_settings()
        self.mock = mock
        self.api_url = api_url if api_url is not None else settings.api_url
        self.api_key = api_key if api_key is not None else settings.api_key
        self.base_url = _normalize_base_url(self.api_url)
        self.endpoint = f"{self.base_url}/v1/chat/completions" if self.base_url else ""

    @track_operation("chat")
    async def stream_markdown(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        on_delta: Optional[Callable[[str, str], Any]] = None,
        max_tokens: Optional[int] = None,
        enable_reasoning: bool = False,
        reasoning_effort: Optional[str] = None,
        reasoning_budget_tokens: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        mock: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Stream progressive Markdown + LaTeX + inline [passage_id] citations in real time."""
        settings = get_settings()
        is_mock = (settings.mock_providers if self.mock is None else self.mock) if mock is None else mock
        expected_model = settings.models.generator
        if not is_mock and not expected_model:
            raise RuntimeError("CHAT_MODEL not configured for live request")
        if expected_model and model != expected_model:
            raise ValueError(f"Semagist only supports the configured model ({expected_model})")
        if not is_mock and (not self.base_url or not self.api_key):
            raise RuntimeError(f"API_URL and API_KEY not configured for live request ({model})")

        if is_mock:
            spans = getattr(self, "stage_payload", {}).get("view", {}).get("spans", [])
            if spans:
                parts = []
                for span in spans[:2]:
                    snippet = span["text"][:320].strip()
                    pid = span["parent_passage_id"]
                    parts.append(f"{snippet} [{pid}]")
                mock_md = "\n\n".join(parts)
            else:
                mock_md = "Not enough evidence was found in the passages checked to answer this question."
                parts = []
            user_prompt = messages[-1].get("content", "") if messages else ""
            no_follow_ups = "Follow-up policy: none" in user_prompt
            if parts:
                fu_tag = "[]" if no_follow_ups else '["How could this method be evaluated?", "Which assumptions should be tested first?"]'
                full_md = (
                    f'{mock_md}\n<follow_ups>{fu_tag}</follow_ups>\n'
                    '<answer_meta>{"disposition":"answered","missing_details":[]}</answer_meta>'
                )
            else:
                full_md = (
                    f'{mock_md}\n<follow_ups>[]</follow_ups>\n'
                    '<answer_meta>{"disposition":"abstained","missing_details":["No evidence passages were retrieved."]}</answer_meta>'
                )
            visible_md = _visible_stream_prefix(mock_md)
            acc = ""
            chunk_size = max(12, len(visible_md) // 4) if visible_md else 1
            for idx in range(0, len(visible_md), chunk_size):
                piece = visible_md[idx : idx + chunk_size]
                acc += piece
                if on_delta:
                    res = on_delta(piece, acc)
                    if inspect.isawaitable(res):
                        await res
            mock_reasoning_tokens = 128 if enable_reasoning else 0
            return {
                "text": full_md,
                "returned_model": "fixture-extractive",
                "finish_reason": "stop",
                "latency_ms": 5.0,
                "reasoning_enabled": bool(enable_reasoning),
                "reasoning_content_present": bool(enable_reasoning),
                "usage_estimated": False,
                "usage_details": {"input_tokens": 300, "output_tokens": 120 + mock_reasoning_tokens, "cached_tokens": 0, "reasoning_tokens": mock_reasoning_tokens},
                "usage": {"input_tokens": 300, "output_tokens": 120 + mock_reasoning_tokens},
            }

        req_timeout = max(30.0, float(timeout_seconds or settings.limits.model_timeout_seconds))
        http_timeout = httpx.Timeout(req_timeout, connect=10.0, pool=settings.capacity.provider_pool_timeout_seconds)
        async with _provider_http_client(http_timeout) as client:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            body = {
                "model": model,
                "messages": messages,
                "temperature": 0.0,
                "stream": True,
                "stream_options": {"include_usage": True},
                "max_tokens": max_tokens or getattr(self, "max_tokens", settings.limits.max_final_answer_tokens),
                **_build_thinking_payload(enable_reasoning, reasoning_effort, reasoning_budget_tokens),
            }
            accumulated: List[str] = []
            finish_reason = "stop"
            returned_model = model
            prompt_tokens = 0
            completion_tokens = 0
            cached_tokens = 0
            reasoning_tokens = 0
            reasoning_content_present = False
            saw_usage = False
            started = time.monotonic()
            ttft_ms: Optional[float] = None
            visible_len_emitted = 0

            try:
                async with client.stream("POST", self.endpoint, json=body, headers=headers, timeout=http_timeout) as stream_res:
                    stream_res.raise_for_status()
                    async for line in stream_res.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except Exception:
                            continue
                        if chunk.get("model"):
                            returned_model = chunk["model"]
                        if chunk.get("usage"):
                            parsed_u = _extract_usage_details(chunk["usage"])
                            prompt_tokens = parsed_u["input_tokens"] or prompt_tokens
                            completion_tokens = parsed_u["output_tokens"] or completion_tokens
                            cached_tokens = parsed_u["cached_tokens"] or cached_tokens
                            reasoning_tokens = parsed_u["reasoning_tokens"] or reasoning_tokens
                            saw_usage = True
                        choice = (chunk.get("choices") or [{}])[0]
                        delta = choice.get("delta") or {}
                        if delta.get("reasoning_content") or delta.get("reasoning"):
                            reasoning_content_present = True
                        content_delta = delta.get("content") or ""
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
                        if content_delta:
                            accumulated.append(content_delta)
                            raw_so_far = "".join(accumulated)
                            cleaned = _strip_reasoning_tags(raw_so_far)
                            if re.search(r"<(?:reasoning|thought|think)\b[^>]*>$", cleaned):
                                continue
                            visible_now = _visible_stream_prefix(cleaned)
                            if len(visible_now) > visible_len_emitted:
                                new_delta = visible_now[visible_len_emitted:]
                                visible_len_emitted = len(visible_now)
                                if ttft_ms is None:
                                    ttft_ms = (time.monotonic() - started) * 1000.0
                                if on_delta:
                                    res = on_delta(new_delta, visible_now)
                                    if inspect.isawaitable(res):
                                        await res
            except Exception as err:
                content = "".join(accumulated)
                estimated_out = completion_tokens if saw_usage else max(0, len(content.encode()) // 4)
                observed = {
                    "input_tokens": prompt_tokens,
                    "output_tokens": estimated_out,
                    "cached_tokens": cached_tokens,
                    "reasoning_tokens": reasoning_tokens,
                    "usage_estimated": not saw_usage,
                }
                raise StagePayloadError(
                    str(err) or "Streaming provider error",
                    observed,
                    finish_reason,
                    returned_model,
                    reasoning_enabled=bool(enable_reasoning),
                    reasoning_content_present=reasoning_content_present,
                ) from err

            latency_ms = (time.monotonic() - started) * 1000.0
            full_text = _strip_reasoning_tags("".join(accumulated)).strip()
            usage_estimated = not saw_usage or prompt_tokens <= 0 or completion_tokens <= 0
            out_tokens = completion_tokens if completion_tokens > 0 else max(0, len(full_text.encode()) // 4)

            if finish_reason in {"length", "max_tokens"} and not full_text:
                raise StagePayloadError(
                    "Token budget exhausted: truncated provider output",
                    {
                        "input_tokens": prompt_tokens,
                        "output_tokens": out_tokens,
                        "cached_tokens": cached_tokens,
                        "reasoning_tokens": reasoning_tokens,
                        "usage_estimated": usage_estimated,
                    },
                    finish_reason,
                    returned_model,
                    reasoning_enabled=bool(enable_reasoning),
                    reasoning_content_present=reasoning_content_present,
                )

            return {
                "text": full_text,
                "returned_model": returned_model,
                "finish_reason": finish_reason,
                "latency_ms": latency_ms,
                "ttft_ms": ttft_ms or latency_ms,
                "reasoning_enabled": bool(enable_reasoning),
                "reasoning_content_present": reasoning_content_present,
                "usage_estimated": usage_estimated,
                "usage_details": {
                    "input_tokens": prompt_tokens,
                    "output_tokens": out_tokens,
                    "cached_tokens": cached_tokens,
                    "reasoning_tokens": reasoning_tokens,
                    "usage_estimated": usage_estimated,
                },
                "usage": {
                    "input_tokens": prompt_tokens,
                    "output_tokens": out_tokens,
                },
            }

    @track_operation("chat")
    async def generate_step(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        mock: Optional[bool] = None,
        on_chunk: Optional[Callable[[str, str], Any]] = None,
        max_tokens: Optional[int] = None,
        enable_reasoning: bool = False,
        reasoning_effort: Optional[str] = None,
        reasoning_budget_tokens: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Send one structured JSON generation request to the configured chat endpoint."""
        settings = get_settings()
        is_mock = (settings.mock_providers if self.mock is None else self.mock) if mock is None else mock
        expected_model = settings.models.generator

        if not is_mock and not expected_model:
            raise RuntimeError("CHAT_MODEL not configured for live request")
        if expected_model and model != expected_model:
            raise ValueError(f"Semagist only supports the configured model ({expected_model})")

        if not is_mock and (not self.base_url or not self.api_key):
            raise RuntimeError(f"API_URL and API_KEY not configured for live request ({model})")

        if is_mock:
            last_msg = message_text(messages[-1]) if messages else ""
            if messages and "You classify requests for Semagist" in message_text(messages[0]):
                data = self.scope_payload
                question = data["question"].lower()
                from backend.app.retrieval.hybrid import is_research_extension_query

                intent = "ideas" if is_research_extension_query(question) else "analysis"
                scope = "literature" if any(
                    term in question for term in ("other papers", "external literature", "paper khác", "bài báo nào khác")
                ) else "paper"
                if any(
                    term in question
                    for term in ("weather", "cook", "pizza", "shopping", "thời tiết", "nấu ăn", "write code", "write a script", "viết code")
                ):
                    scope = "refuse"
                from backend.app.agent.scope import detect_question_language
                return {
                    "research_plan": {
                        "scope": scope,
                        "intent": intent,
                        "query": data["paper_title"][:200] if scope == "literature" else "",
                        "paper_query": question[:256],
                        "language": detect_question_language(data.get("question", "")),
                    },
                    "usage": {"input_tokens": 100, "output_tokens": 30},
                }

            if getattr(self, "expected_stage", None) in {"draft0", "audit0", "correction1", "audit1"}:
                res = mock_answering_stage(self.expected_stage, self.stage_payload)
                if enable_reasoning:
                    mock_rt = 128
                    res["reasoning_enabled"] = True
                    res["reasoning_content_present"] = True
                    res["usage"] = {
                        "input_tokens": res["usage"]["input_tokens"],
                        "output_tokens": res["usage"]["output_tokens"] + mock_rt,
                    }
                    res["usage_details"] = {
                        "input_tokens": res["usage"]["input_tokens"],
                        "output_tokens": res["usage"]["output_tokens"],
                        "cached_tokens": 0,
                        "reasoning_tokens": mock_rt,
                    }
                else:
                    res["reasoning_enabled"] = False
                    res["reasoning_content_present"] = False
                return res

            full_context = "\n".join(message_text(m) for m in messages)
            eids = [
                eid
                for eid in re.findall(r"\[([a-zA-Z0-9_.-]+)\]", full_context)
                if eid not in ("role", "user", "assistant", "system", "tool") and not eid.endswith("...")
            ]
            cited_ids = [eids[0]] if eids else ["S1.p1"]
            if len(eids) > 1 and any(e.startswith("ext_") for e in eids):
                in_paper = [e for e in eids if not e.startswith("ext_")]
                external = [e for e in eids if e.startswith("ext_")]
                cited_ids = ([in_paper[0]] if in_paper else []) + ([external[0]] if external else [])
            elif len(eids) > 1:
                cited_ids = eids[:2]
            if any(k in last_msg.lower() for k in ("extension", "promising", "direction", "external")):
                mock_text = (
                    "To extend the paper beyond its quadratic attention limitation, a promising research direction "
                    "is integrating sparse locality-sensitive hashing or IO-aware tiling. Concrete implementation "
                    "involves replacing standard softmax attention with block-tiled CUDA kernels, evaluated on "
                    "Long Range Arena benchmarks with compute budget assumptions."
                )
            else:
                mock_text = "The paper introduces the Transformer model relying on self-attention mechanisms without recurrence."

            if on_chunk:
                try:
                    res = on_chunk(mock_text, mock_text)
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass

            return {
                "follow_ups": ["How could this method be evaluated?", "Which assumptions should be tested first?"],
                "answer_blocks": [AnswerBlock(text=mock_text, evidence_ids=cited_ids)],
                "finish_reason": "stop",
                "usage": {"input_tokens": 250, "output_tokens": 50},
            }

        req_timeout = max(30.0, float(timeout_seconds or settings.limits.model_timeout_seconds))
        http_timeout = httpx.Timeout(req_timeout, connect=10.0, pool=settings.capacity.provider_pool_timeout_seconds)
        async with _provider_http_client(http_timeout) as client:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            body: Dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": 0.0,
                "stream": bool(on_chunk),
                "max_tokens": max_tokens or getattr(self, "max_tokens", settings.limits.max_final_answer_tokens),
                "tool_choice": "none",
                "response_format": stage_response_format(getattr(self, 'expected_stage', None)),
                **_build_thinking_payload(enable_reasoning, reasoning_effort, reasoning_budget_tokens),
            }
            if body["stream"]:
                body["stream_options"] = {"include_usage": True}

            if on_chunk:
                accumulated_content: List[str] = []
                finish_reason = "stop"
                returned_model = model
                prompt_tokens = 0
                completion_tokens = 0
                cached_tokens = 0
                reasoning_tokens = 0
                reasoning_content_present = False
                saw_usage = False
                started = time.monotonic()

                try:
                    async with client.stream("POST", self.endpoint, json=body, headers=headers, timeout=http_timeout) as stream_res:
                        stream_res.raise_for_status()
                        async for line in stream_res.aiter_lines():
                            if not line.startswith("data: "):
                                continue
                            data_str = line[6:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                                if chunk.get("model"):
                                    returned_model = chunk["model"]
                                if "usage" in chunk and chunk["usage"]:
                                    parsed_u = _extract_usage_details(chunk["usage"])
                                    prompt_tokens = parsed_u["input_tokens"] or prompt_tokens
                                    completion_tokens = parsed_u["output_tokens"] or completion_tokens
                                    cached_tokens = parsed_u["cached_tokens"] or cached_tokens
                                    reasoning_tokens = parsed_u["reasoning_tokens"] or reasoning_tokens
                                    saw_usage = True
                                choice = (chunk.get("choices") or [{}])[0]
                                delta = choice.get("delta", {})
                                if delta.get("reasoning_content") or delta.get("reasoning"):
                                    reasoning_content_present = True
                                content_delta = delta.get("content", "")
                                if choice.get("finish_reason"):
                                    finish_reason = choice["finish_reason"]
                                if content_delta:
                                    accumulated_content.append(content_delta)
                                    full_raw = "".join(accumulated_content)
                                    partial_text = extract_partial_answer_text(full_raw)
                                    res = on_chunk(content_delta, partial_text)
                                    if inspect.isawaitable(res):
                                        await res
                            except Exception:
                                continue
                except Exception as err:
                    content = "".join(accumulated_content)
                    estimated_out = completion_tokens if saw_usage else max(0, len(content.encode()) // 4)
                    observed = {
                        "input_tokens": prompt_tokens,
                        "output_tokens": estimated_out,
                        "cached_tokens": cached_tokens,
                        "reasoning_tokens": reasoning_tokens,
                        "usage_estimated": not saw_usage,
                    }
                    raise StagePayloadError(
                        str(err) or "Streaming provider error",
                        observed,
                        finish_reason,
                        returned_model,
                        reasoning_enabled=bool(enable_reasoning),
                        reasoning_content_present=reasoning_content_present,
                    ) from err

                latency_ms = (time.monotonic() - started) * 1000.0
                content = "".join(accumulated_content)
                usage_estimated = not saw_usage or prompt_tokens <= 0 or completion_tokens <= 0
                out_tokens = completion_tokens if completion_tokens > 0 else max(0, len(content.encode()) // 4)

                if finish_reason in {"length", "max_tokens"}:
                    raise StagePayloadError(
                        "Token budget exhausted: truncated provider output",
                        {
                            "input_tokens": prompt_tokens,
                            "output_tokens": out_tokens,
                            "cached_tokens": cached_tokens,
                            "reasoning_tokens": reasoning_tokens,
                            "usage_estimated": usage_estimated,
                        },
                        finish_reason,
                        returned_model,
                        reasoning_enabled=bool(enable_reasoning),
                        reasoning_content_present=reasoning_content_present,
                    )

                try:
                    parsed = parse_response_content(
                        content,
                        getattr(self, "expected_stage", None),
                        getattr(self, "expected_bindings", None),
                    )
                except (ValueError, RuntimeError) as err:
                    raise StagePayloadError(
                        "Malformed structured provider output",
                        {
                            "input_tokens": prompt_tokens,
                            "output_tokens": out_tokens,
                            "cached_tokens": cached_tokens,
                            "reasoning_tokens": reasoning_tokens,
                            "usage_estimated": usage_estimated,
                        },
                        finish_reason,
                        returned_model,
                        reasoning_enabled=bool(enable_reasoning),
                        reasoning_content_present=reasoning_content_present,
                        visible_output=content,
                    ) from err

                return {
                    **parsed,
                    "returned_model": returned_model,
                    "finish_reason": finish_reason,
                    "latency_ms": latency_ms,
                    "reasoning_enabled": bool(enable_reasoning),
                    "reasoning_content_present": reasoning_content_present,
                    "usage_estimated": usage_estimated,
                    "usage_details": {
                        "input_tokens": prompt_tokens,
                        "output_tokens": out_tokens,
                        "cached_tokens": cached_tokens,
                        "reasoning_tokens": reasoning_tokens,
                        "usage_estimated": usage_estimated,
                    },
                    "usage": {
                        "input_tokens": prompt_tokens,
                        "output_tokens": out_tokens,
                    },
                }

            started = time.monotonic()
            res = await client.post(self.endpoint, json=body, headers=headers, timeout=http_timeout)
            latency_ms = (time.monotonic() - started) * 1000.0
            res.raise_for_status()
            data = res.json()
            choice = data["choices"][0]
            finish_reason = choice.get("finish_reason", "stop")
            message = choice.get("message", {})
            reasoning_content_present = bool(message.get("reasoning_content") or message.get("reasoning"))
            raw_u = data.get("usage")
            observed_usage = _extract_usage_details(raw_u)
            observed_usage["usage_estimated"] = not isinstance(raw_u, dict) or observed_usage["input_tokens"] <= 0
            if finish_reason in {"length", "max_tokens"}:
                raise StagePayloadError(
                    "Truncated provider output",
                    observed_usage,
                    finish_reason,
                    data.get("model"),
                    reasoning_enabled=bool(enable_reasoning),
                    reasoning_content_present=reasoning_content_present,
                )

            try:
                parsed = parse_response_content(
                    message_text(message),
                    getattr(self, "expected_stage", None),
                    getattr(self, "expected_bindings", None),
                )
            except (ValueError, RuntimeError) as err:
                raise StagePayloadError(
                    "Malformed structured provider output",
                    observed_usage,
                    finish_reason,
                    data.get("model"),
                    reasoning_enabled=bool(enable_reasoning),
                    reasoning_content_present=reasoning_content_present,
                    visible_output=message_text(message),
                ) from err

            return {
                **parsed,
                "returned_model": data.get("model"),
                "system_fingerprint": data.get("system_fingerprint"),
                "finish_reason": finish_reason,
                "latency_ms": latency_ms,
                "reasoning_enabled": bool(enable_reasoning),
                "reasoning_content_present": reasoning_content_present,
                "usage_estimated": observed_usage["usage_estimated"],
                "usage_details": observed_usage,
                "usage": {
                    "input_tokens": observed_usage["input_tokens"],
                    "output_tokens": observed_usage["output_tokens"],
                },
            }


class VisionClient:
    """Image extraction only. Cannot select a generator or produce a chat answer."""
    def __init__(self, mock=None):
        settings = get_settings()
        self.mock = mock
        self.api_key = settings.api_key
        self.base_url = _normalize_base_url(settings.api_url)
        self.endpoint = f'{self.base_url}/v1/chat/completions'

    @track_operation('vision')
    async def extract(self, *, model, messages, max_tokens=4096, timeout_seconds=120):
        from backend.app.agent.vision import VisualExtraction, normalize_visual_extraction_payload
        settings = get_settings()
        if not settings.models.vision or model != settings.models.vision:
            raise ValueError('Unsupported vision model')
        image_count = max(1, sum(p.get('type') == 'image_url' for m in messages for p in (m['content'] if isinstance(m['content'], list) else [])))
        mock = settings.mock_providers if self.mock is None else self.mock
        if mock:
            count = sum(p.get('type') == 'image_url' for m in messages for p in (m['content'] if isinstance(m['content'], list) else []))
            return {'observations':[dict(image_index=i, readable=False, observations='', uncertainty=['Image is unreadable.']) for i in range(count)],
                'usage':{'input_tokens':100,'output_tokens':30},'usage_details':{'input_tokens':100,'output_tokens':30},'returned_model':model}
        if not self.base_url or not self.api_key:
            raise RuntimeError('Vision provider is not configured')
        timeout = httpx.Timeout(timeout_seconds, connect=10, pool=settings.capacity.provider_pool_timeout_seconds)
        async with _provider_http_client(timeout) as client:
            response = await client.post(self.endpoint, headers={'Authorization':f'Bearer {self.api_key}'}, timeout=timeout,
                json={'model':model,'messages':messages,'temperature':0,'max_tokens':max_tokens,
                      'response_format':{'type':'json_object'}})
            response.raise_for_status()
            data = response.json()
        raw_usage = data.get('usage')
        usage = _extract_usage_details(raw_usage)
        usage['usage_estimated'] = not isinstance(raw_usage, dict) or usage['input_tokens'] <= 0
        try:
            choice = data['choices'][0]
            finish_reason = choice.get('finish_reason')
            if finish_reason in {'length', 'max_tokens'}:
                raise StagePayloadError('Truncated visual extraction', usage, finish_reason, data.get('model'))
            raw_content = message_text(choice['message']).strip()
            # Strip only provider reasoning BEFORE the JSON/fence. Literal tags
            # transcribed inside an image observation are source data.
            raw_content = re.sub(r'\A(?:\s*<(reasoning|thought|think)\b[^>]*>[\s\S]*?</\1\s*>\s*)+', '', raw_content, flags=re.I)
            fence_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', raw_content, re.I)
            if fence_match:
                raw_content = fence_match.group(1).strip()
            try:
                parsed_obj = json.loads(raw_content, strict=False)
            except ValueError:
                repaired = repair_math_json(raw_content)
                obj_start, obj_end = repaired.find('{'), repaired.rfind('}')
                arr_start, arr_end = repaired.find('['), repaired.rfind(']')
                if obj_start != -1 and obj_end > obj_start and (arr_start == -1 or obj_start < arr_start):
                    candidate = repaired[obj_start : obj_end + 1]
                elif arr_start != -1 and arr_end > arr_start:
                    candidate = repaired[arr_start : arr_end + 1]
                else:
                    candidate = repaired
                try:
                    parsed_obj = json.loads(candidate, strict=False)
                except json.JSONDecodeError:
                    parsed_obj = load_repaired_json(candidate)
            normalized_payload = normalize_visual_extraction_payload(parsed_obj, expected_count=image_count)
            result = VisualExtraction.model_validate(normalized_payload)
            returned_model = str(data.get('model') or model).strip()
            if returned_model.split('/')[-1].casefold() != model.split('/')[-1].casefold():
                raise ValueError('Unexpected visual extraction model')
        except StagePayloadError:
            raise
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise StagePayloadError('Malformed visual extraction contract', usage, 'error', data.get('model')) from error
        return {**result.model_dump(mode='json'), 'usage_details':usage,
                'usage':{'input_tokens':usage['input_tokens'],'output_tokens':usage['output_tokens']},
                'returned_model':data.get('model',model),'finish_reason':choice.get('finish_reason')}
