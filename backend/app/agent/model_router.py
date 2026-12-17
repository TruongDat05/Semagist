"""Mode-aware execution with bounded physical attempts and usage accounting."""
from enum import Enum
from typing import Any, List, Optional
from pydantic import BaseModel
from backend.app.core.config import CHAT_TOKEN_LIMIT, get_settings


class RoutingMode(str, Enum):
    SINGLE_MODEL = "single_model"


class AttemptRecord(BaseModel):
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    reasoning_enabled: bool = False
    reasoning_content_present: bool = False
    latency_ms: float = 0.0
    stage: str = "unified"
    returned_model: Optional[str] = None
    system_fingerprint: Optional[str] = None
    finish_reason: Optional[str] = None
    usage_estimated: bool = False
    elapsed_seconds: float = 0
    success: bool = True
    error_type: Optional[str] = None
    billing_attempt_id: Optional[str] = None
    admission_denied: bool = False


def _billing_attempt_id(error):
    """Timeouts wrap cancellation; retain the physical attempt across its cause chain."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if getattr(error,'billing_attempt_id',None):
            return error.billing_attempt_id
        error = getattr(error, '__cause__', None) or getattr(error, '__context__', None)
    return None


def _is_admission_denied(error):
    """Propagate pre-call/no-network admission_denied across timeout cause chains."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if getattr(error,'admission_denied',False):
            return True
        error = getattr(error, '__cause__', None) or getattr(error, '__context__', None)
    return False


def normalize_provider_error(err: Any) -> str:
    """Normalize raw exceptions or provider error strings into recognized category keys."""
    import asyncio
    import httpx
    if _is_admission_denied(err) or isinstance(err, asyncio.CancelledError):
        return "budget_or_cancelled"
    if getattr(err, "error_type", None):
        return err.error_type
    if isinstance(err, (asyncio.TimeoutError, httpx.TimeoutException)):
        return "provider_timeout"
    if isinstance(err, (httpx.RemoteProtocolError, httpx.ReadError)):
        return "provider_incomplete_stream"
    response = _provider_response(err)
    if response is not None:
        status = response.status_code
        if status in {408,504,524}:
            return 'provider_timeout'
        if 500 <= status <= 599:
            return f'provider_{status}'
        if 400 <= status < 500:
            return {401: "authentication_error", 403: "authentication_error",
                    402: "budget_or_cancelled", 404: "endpoint_not_found",
                    429: "rate_limit_429"}.get(status, "provider_error")
    if isinstance(err, httpx.NetworkError):
        return "provider_unavailable"
    if getattr(err,'finish_reason',None) in {'length','max_tokens'}:
        return 'truncated_output'
    err_str = str(err).lower()
    if any(x in err_str for x in ("401", "403", "not configured", "authentication", "api key")):
        return "authentication_error"
    if any(x in err_str for x in ("budget", "quota", "payment", "402", "cancel")):
        return "budget_or_cancelled"
    if "incomplete chunked read" in err_str or "peer closed connection" in err_str:
        return "provider_incomplete_stream"
    if "empty generation" in err_str:
        return "provider_empty_response"
    if "404" in err_str:
        return "endpoint_not_found"
    if "429" in err_str or "rate limit" in err_str:
        return "rate_limit_429"
    if "524" in err_str:
        return "provider_timeout"
    if "500" in err_str:
        return "provider_500"
    if "502" in err_str:
        return "provider_502"
    if "503" in err_str:
        return "provider_503"
    if "504" in err_str:
        return "provider_504"
    if "timeout" in err_str:
        return "provider_timeout"
    if "connect" in err_str or "connection" in err_str or "unavailable" in err_str:
        return "provider_unavailable"
    if "malformed" in err_str or "json" in err_str:
        return "malformed_output"
    return "provider_error"


def is_transient_provider_error(category: str) -> bool:
    return category in {
        'provider_timeout', 'provider_unavailable', 'rate_limit_429',
        'provider_500', 'provider_502', 'provider_503', 'provider_504',
        'provider_empty_response', 'provider_incomplete_stream',
    }


def _provider_response(error):
    seen=set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        response=getattr(error,'response',None)
        if response is not None:
            return response
        error=getattr(error,'__cause__',None) or getattr(error,'__context__',None)
    return None


class ModelRouter:
    """Turn accounting, mode-aware model selection, and budget enforcement."""

    def __init__(
        self,
        mode: RoutingMode = RoutingMode.SINGLE_MODEL,
        token_budget: int = CHAT_TOKEN_LIMIT,
        settings=None,
        *,
        deep_research: bool = False,
    ):
        self.settings = settings or get_settings()
        self.mode = RoutingMode.SINGLE_MODEL
        self.deep_research = bool(deep_research)
        self.primary_model = self.settings.models.generator_for(deep_research=self.deep_research)
        self.token_budget = token_budget
        self.usage_estimated = False
        self.budget_exhausted = False
        self.active_model = self.primary_model
        self.attempts: List[AttemptRecord] = []

    def configure_for_mode(self, settings, *, deep_research: bool = False) -> str:
        """Update active settings and model selection for Normal vs Deep mode."""
        self.settings = settings
        self.deep_research = bool(deep_research)
        self.primary_model = settings.models.generator_for(deep_research=self.deep_research)
        self.active_model = self.primary_model
        return self.active_model

    def get_active_model(self) -> str:
        """Return the configured active model identifier."""
        return self.active_model

    def llm_attempt_count(self) -> int:
        """Count non-vision LLM attempts so sequential image extraction does not starve downstream stages."""
        return sum(1 for a in self.attempts if a.stage != 'vision')

    def handle_attempt_failure(
        self,
        error_type: str,
        remaining_turn_seconds: float,
    ) -> bool:
        """Record a failed physical attempt."""
        self.attempts.append(
            AttemptRecord(
                model=self.active_model,
                success=False,
                error_type=error_type,
            )
        )
        return False

    def record_success(self, input_tokens: int, output_tokens: int) -> None:
        """Record successful model step usage."""
        self.attempts.append(
            AttemptRecord(
                model=self.active_model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                success=True,
            )
        )

    def record_attempt_failure(self, error_type: str) -> None:
        """Record an attempt failure."""
        self.attempts.append(
            AttemptRecord(
                model=self.active_model,
                success=False,
                error_type=error_type,
            )
        )


def _filter_supported_kwargs(fn, optional_kwargs):
    import inspect
    try:
        sig = inspect.signature(fn)
    except (ValueError, TypeError):
        return {}
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return {k: v for k, v in optional_kwargs.items() if v is not None}
    return {k: v for k, v in optional_kwargs.items() if k in params and v is not None}


async def generate_reliably(*args, recover_incomplete=False, **kwargs):
    """Bounded transport retry, sharing the same physical-attempt and turn limits.

    Deterministic contract/auth/admission failures never trigger another paid
    call. Deep structured stages may retry incomplete output without thinking:
    some providers ignore thinking budgets and consume the entire output cap.
    The repair controller remains the only owner of answer correction.
    """
    import asyncio
    import time
    router = args[0]
    deadline = args[4] if len(args) > 4 else kwargs['deadline']
    max_attempts = 3
    for attempt in range(max_attempts):
        try:
            call_args, call_kwargs = list(args), dict(kwargs)
            if recover_incomplete and not attempt:
                remaining = deadline - time.monotonic()
                if remaining > 35:
                    # Keep a bounded direct retry inside the same stage/turn
                    # deadline, including the caller's final-audit reserve.
                    if len(call_args) > 4:
                        call_args[4] = deadline - 25
                    else:
                        call_kwargs['deadline'] = deadline - 25
                else:
                    call_kwargs['enable_reasoning'] = False
            return await generate_bounded(*call_args, **call_kwargs)
        except Exception as error:
            category = normalize_provider_error(error)
            incomplete = recover_incomplete and category in {'truncated_output', 'provider_timeout'}
            transient = is_transient_provider_error(category)
            # Keep empty-response and incomplete-output retries bounded to 1 retry (2 total calls).
            allowed_retries = 1 if (incomplete or category == 'provider_empty_response') else 2
            from backend.app.core.http import retry_delay
            response = _provider_response(error)
            retry_after = 0 if incomplete and response is None else retry_delay(response, attempt)
            if (getattr(error, "emitted_visible", False) or attempt >= allowed_retries or not (transient or incomplete)
                    or router.llm_attempt_count() >= router.settings.limits.max_provider_attempts
                    or retry_after is None or time.monotonic() + retry_after + 10 >= deadline):
                raise
            if incomplete:
                kwargs['enable_reasoning'] = False
            await asyncio.sleep(retry_after)


def _resolve_stage_token_budgets(router, estimated, stage, output_token_cap, enable_reasoning=None, reasoning_budget_tokens=None):
    limits = router.settings.limits
    ans_cfg = getattr(router.settings, "answering", None)
    used_input = sum(a.input_tokens for a in router.attempts)
    used_output = sum(a.output_tokens for a in router.attempts)
    if used_input + estimated > limits.max_input_tokens or used_output >= limits.max_output_tokens:
        raise RuntimeError("Token budget exhausted")
    chat_remaining = router.token_budget - used_input - used_output - estimated
    if chat_remaining < 128:
        router.budget_exhausted = True
        raise RuntimeError("Chat token budget exhausted. Start a new chat.")
    stage_cap = output_token_cap if stage in {"audit0", "audit1", "scope"} else (
        min(output_token_cap, limits.max_final_answer_tokens) if output_token_cap is not None else None
    )
    answer_cap = min(stage_cap or limits.max_final_answer_tokens, limits.max_output_tokens - used_output, chat_remaining)
    if limits.model_context_tokens is None or estimated + answer_cap > limits.model_context_tokens:
        raise RuntimeError("Configured model context admission exhausted")
    reasoning_on = bool(
        getattr(ans_cfg, "enable_reasoning", False) if enable_reasoning is None else enable_reasoning
    ) and stage != "scope"
    reasoning_budget = int(getattr(ans_cfg, "reasoning_budget_tokens", 0) or 0) if reasoning_on else 0
    if reasoning_budget_tokens is not None:
        reasoning_budget = min(reasoning_budget, max(0, int(reasoning_budget_tokens)))
    reasoning_effort = getattr(ans_cfg, "reasoning_effort", None) or ("high" if reasoning_on else None)
    context_headroom = max(0, limits.model_context_tokens - estimated - answer_cap)
    effective_reasoning_budget = min(reasoning_budget, context_headroom) if reasoning_on else 0
    total_max_tokens = min(
        answer_cap + effective_reasoning_budget,
        limits.max_output_tokens - used_output,
        chat_remaining,
        limits.model_context_tokens - estimated,
    )
    return answer_cap, total_max_tokens, reasoning_on, reasoning_effort, effective_reasoning_budget


async def generate_bounded(router, gateway, messages, tools, deadline, on_chunk=None, output_token_cap=None, stage="legacy", enable_reasoning=None, reasoning_budget_tokens=None):
    import asyncio
    import time
    limits = router.settings.limits
    remaining = deadline - time.monotonic()
    # UTF-8 bytes are a conservative token upper bound, including tool schemas.
    estimated = estimate_input_tokens(messages, tools)
    if remaining <= 0 or router.llm_attempt_count() >= limits.max_provider_attempts:
        raise RuntimeError("Turn deadline or attempt budget exhausted")
    _, total_max_tokens, reasoning_on, reasoning_effort, reasoning_budget = _resolve_stage_token_budgets(
        router, estimated, stage, output_token_cap, enable_reasoning=enable_reasoning,
        reasoning_budget_tokens=reasoning_budget_tokens,
    )
    model = router.get_active_model()
    gateway.max_tokens = total_max_tokens
    model_timeout = limits.model_timeout_seconds
    timeout = min(remaining, model_timeout)
    started = time.monotonic()
    gateway.expected_stage = stage
    optional_kwargs = {
        "on_chunk": on_chunk,
        "max_tokens": total_max_tokens,
        "enable_reasoning": reasoning_on if reasoning_on else None,
        "reasoning_effort": reasoning_effort if reasoning_on else None,
        "reasoning_budget_tokens": reasoning_budget if (reasoning_on and reasoning_budget > 0) else None,
        "timeout_seconds": timeout if reasoning_on else None,
        "_caller_retries": True,
    }
    try:
        call_kwargs = _filter_supported_kwargs(gateway.generate_step, optional_kwargs)
        # Direct awaiting preserves cancellation metadata on Python 3.11 as well.
        async with asyncio.timeout(timeout):
            result = await gateway.generate_step(model=model, messages=messages, tools=tools, **call_kwargs)
    except asyncio.CancelledError as cancelled:
        elapsed = time.monotonic() - started
        denied = _is_admission_denied(cancelled)
        router.record_attempt_failure("budget_or_cancelled" if denied else "cancelled")
        attempt = router.attempts[-1]
        attempt.billing_attempt_id = _billing_attempt_id(cancelled)
        attempt.admission_denied = denied
        attempt.stage = stage
        attempt.reasoning_enabled = reasoning_on
        attempt.elapsed_seconds = elapsed
        attempt.latency_ms = elapsed * 1000.0
        if denied:
            attempt.input_tokens = 0
            attempt.output_tokens = 0
            attempt.usage_estimated = False
        else:
            attempt.input_tokens = estimated
            attempt.output_tokens = gateway.max_tokens
            attempt.usage_estimated = True
        router.usage_estimated = any(a.usage_estimated for a in router.attempts)
        raise
    except Exception as err:
        elapsed = time.monotonic() - started
        is_admission_denied = _is_admission_denied(err)
        router.record_attempt_failure(normalize_provider_error(err))
        attempt = router.attempts[-1]
        attempt.stage = stage
        attempt.billing_attempt_id = _billing_attempt_id(err)
        attempt.admission_denied = is_admission_denied
        attempt.reasoning_enabled = bool(getattr(err, "reasoning_enabled", reasoning_on))
        attempt.reasoning_content_present = bool(getattr(err, "reasoning_content_present", False))
        attempt.elapsed_seconds = elapsed
        attempt.latency_ms = elapsed * 1000.0
        if is_admission_denied:
            attempt.input_tokens = 0
            attempt.output_tokens = 0
            attempt.usage_estimated = False
        else:
            # Unknown usage after a failed attempt is reserved conservatively.
            attempt.input_tokens = estimated
            attempt.output_tokens = gateway.max_tokens
            attempt.usage_estimated = True
            observed = getattr(err, "usage", None)
            if observed and observed.get("input_tokens") and observed.get("output_tokens") is not None:
                attempt.input_tokens = observed["input_tokens"]
                attempt.output_tokens = observed["output_tokens"]
                attempt.cached_tokens = int(observed.get("cached_tokens") or 0)
                attempt.reasoning_tokens = int(observed.get("reasoning_tokens") or 0)
                attempt.usage_estimated = bool(observed.get("usage_estimated", getattr(err, "usage_estimated", False)))
        attempt.finish_reason = getattr(err, "finish_reason", None)
        attempt.returned_model = getattr(err, "returned_model", None)
        router.usage_estimated = any(a.usage_estimated for a in router.attempts)
        raise
    used_input = sum(a.input_tokens for a in router.attempts)
    used_output = sum(a.output_tokens for a in router.attempts)
    elapsed = time.monotonic() - started
    raw_usage = result.get("usage")
    details = result.get("usage_details") if isinstance(result.get("usage_details"), dict) else {}
    usage = dict(raw_usage) if isinstance(raw_usage, dict) else {}
    estimated_usage = bool(
        result.get("usage_estimated")
        if "usage_estimated" in result
        else details.get("usage_estimated", usage.get("usage_estimated", False))
    )
    if not isinstance(usage.get("input_tokens"), int) or usage["input_tokens"] <= 0:
        usage["input_tokens"] = estimated
        estimated_usage = True
    if (not isinstance(usage.get("output_tokens"), int) or usage["output_tokens"] < 0
            or (estimated_usage and usage["output_tokens"] == 0)):
        usage["output_tokens"] = gateway.max_tokens
        estimated_usage = True
    router.usage_estimated |= estimated_usage
    router.record_success(usage["input_tokens"], usage["output_tokens"])
    router.attempts[-1].billing_attempt_id = result.get('billing_attempt_id')
    router.attempts[-1].cached_tokens = int(details.get("cached_tokens") or usage.get("cached_tokens") or 0)
    router.attempts[-1].reasoning_tokens = int(details.get("reasoning_tokens") or usage.get("reasoning_tokens") or 0)
    router.attempts[-1].reasoning_enabled = bool(result.get("reasoning_enabled", reasoning_on))
    router.attempts[-1].reasoning_content_present = bool(result.get("reasoning_content_present", False))
    router.attempts[-1].stage = stage
    router.attempts[-1].returned_model = result.get("returned_model")
    router.attempts[-1].system_fingerprint = result.get("system_fingerprint")
    router.attempts[-1].finish_reason = result.get("finish_reason")
    router.attempts[-1].elapsed_seconds = elapsed
    router.attempts[-1].latency_ms = float(result.get("latency_ms") or (elapsed * 1000.0))
    router.attempts[-1].usage_estimated = estimated_usage
    if sum(a.input_tokens + a.output_tokens for a in router.attempts) >= router.token_budget:
        router.budget_exhausted = True
    if used_input + usage.get("input_tokens", 0) > limits.max_input_tokens or used_output + usage.get("output_tokens", 0) > limits.max_output_tokens:
        raise RuntimeError("Provider exceeded token budget")
    return result


def estimate_input_tokens(messages, tools=None):
    """Conservative token upper bound (~3 UTF-8 bytes/token) for text; reserve vision tokens."""
    import json
    normalized = []
    image_count = 0
    for message in messages:
        message = dict(message)
        if isinstance(message.get("content"), list):
            image_count += sum(part.get("type") == "image_url" for part in message["content"])
            message["content"] = [part for part in message["content"] if part.get("type") != "image_url"]
        normalized.append(message)
    utf8_bytes = len(json.dumps([normalized, tools], ensure_ascii=False).encode())
    return (utf8_bytes + 2) // 3 + image_count * 8192


_CREDIT_ERROR_TRANSLATIONS = {
    'CREDIT_SHORTFALL': {
        'vi': 'Credit khả dụng chưa đủ cho yêu cầu này. Hãy kiểm tra số dư và khoản tạm giữ trong mục Sử dụng.',
        'en': 'Not enough available Credits for this request. Check your balance and holds in Usage & Billing.',
        'fr': 'Crédits disponibles insuffisants pour cette demande. Vérifiez votre solde et vos réservations.',
        'de': 'Für diese Anfrage reichen die verfügbaren Credits nicht aus. Prüfen Sie Guthaben und Reservierungen.',
        'zh': '可用积分不足以完成此次请求。请查看余额和预留积分。',
        'es': 'No hay créditos disponibles suficientes para esta solicitud. Revisa el saldo y las reservas.',
    },
    'WINDOW_SHORTFALL': {
        'vi': 'Yêu cầu này vượt quá hạn mức còn khả dụng trong {window}. Xem thời gian khôi phục trong mục Sử dụng.',
        'en': 'This request exceeds your available {window} allowance. Check Usage for recovery times.',
        'fr': 'Cette demande dépasse le quota disponible ({window}). Consultez votre utilisation.',
        'de': 'Diese Anfrage übersteigt das verfügbare Kontingent ({window}). Prüfen Sie Ihre Nutzung.',
        'zh': '本次请求超出剩余可用额度（{window}）。请查看用量。',
        'es': 'Esta solicitud supera el límite disponible ({window}). Consulta tu uso.',
    },
    'INSUFFICIENT_CREDITS': {
        'vi': 'Tài khoản của bạn đã hết Credit. Vui lòng nạp thêm Credit hoặc nhập mã quà tặng để tiếp tục.',
        'en': 'Your Credits are exhausted. Please top up Credits or redeem a gift code to continue.',
        'fr': 'Vos crédits sont épuisés. Veuillez recharger vos crédits ou utiliser un code cadeau pour continuer.',
        'de': 'Ihr Credit-Guthaben ist aufgebraucht. Bitte laden Sie Credits auf oder lösen Sie einen Geschenkcode ein.',
        'zh': '您的积分已耗尽，请充值或兑换礼品码后继续使用。',
        'es': 'Tus créditos se han agotado. Recarga créditos o canjea un código regalo para continuar.',
    },
    'ROLLING_TOKEN_LIMIT': {
        'vi': 'Bạn đã hết hạn mức token trong khung giờ hiện tại. Vui lòng kiểm tra mục Sử dụng hoặc nạp thêm Credit.',
        'en': 'You have reached your token quota for the current 5-hour window. Check Usage for recovery times or top up Credits.',
        'fr': 'Vous avez atteint votre quota de jetons pour la fenêtre actuelle (5 h). Vérifiez votre utilisation ou rechargez vos crédits.',
        'de': 'Sie haben Ihr Token-Kontingent für das aktuelle 5-Stunden-Fenster erreicht. Prüfen Sie die Nutzung oder laden Sie Credits auf.',
        'zh': '您已用完当前 5 小时窗口的 Token 配额，请查看用量恢复时间或充值积分。',
        'es': 'Has agotado tu cuota de tokens para la ventana actual (5 h). Revisa Uso o recarga créditos.',
    },
    'ROLLING_TOKEN_LIMIT_5H': {
        'vi': 'Bạn đã hết hạn mức token trong khung giờ hiện tại. Vui lòng kiểm tra mục Sử dụng hoặc nạp thêm Credit.',
        'en': 'You have reached your token quota for the current 5-hour window. Check Usage for recovery times or top up Credits.',
        'fr': 'Vous avez atteint votre quota de jetons pour la fenêtre actuelle (5 h). Vérifiez votre utilisation ou rechargez vos crédits.',
        'de': 'Sie haben Ihr Token-Kontingent für das aktuelle 5-Stunden-Fenster erreicht. Prüfen Sie die Nutzung oder laden Sie Credits auf.',
        'zh': '您已用完当前 5 小时窗口的 Token 配额，请查看用量恢复时间或充值积分。',
        'es': 'Has agotado tu cuota de tokens para la ventana actual (5 h). Revisa Uso o recarga créditos.',
    },
    'ROLLING_TOKEN_LIMIT_7D': {
        'vi': 'Bạn đã hết hạn mức token trong tuần hiện tại. Vui lòng kiểm tra mục Sử dụng hoặc nạp thêm Credit.',
        'en': 'You have reached your weekly token quota (7 days). Check Usage for recovery times or top up Credits.',
        'fr': 'Vous avez atteint votre quota de jetons hebdomadaire (7 jours). Vérifiez votre utilisation ou rechargez vos crédits.',
        'de': 'Sie haben Ihr wöchentliches Token-Kontingent (7 Tage) erreicht. Prüfen Sie die Nutzung oder laden Sie Credits auf.',
        'zh': '您已达到本周（7 天）的 Token 配额上限，请查看用量恢复时间或充值积分。',
        'es': 'Has alcanzado tu cuota semanal de tokens (7 días). Revisa Uso o recarga créditos.',
    },
    'WEEKLY_TOKEN_LIMIT': {
        'vi': 'Bạn đã hết hạn mức token trong tuần hiện tại. Vui lòng kiểm tra mục Sử dụng hoặc nạp thêm Credit.',
        'en': 'You have reached your weekly token quota (7 days). Check Usage for recovery times or top up Credits.',
        'fr': 'Vous avez atteint votre quota de jetons hebdomadaire (7 jours). Vérifiez votre utilisation ou rechargez vos crédits.',
        'de': 'Sie haben Ihr wöchentliches Token-Kontingent (7 Tage) erreicht. Prüfen Sie die Nutzung oder laden Sie Credits auf.',
        'zh': '您已达到本周（7 天）的 Token 配额上限，请查看用量恢复时间或充值积分。',
        'es': 'Has alcanzado tu cuota semanal de tokens (7 días). Revisa Uso o recarga créditos.',
    },
    'TOKEN_LIMIT_REACHED': {
        'vi': 'Bạn đã chạm giới hạn token nghiên cứu hiện tại. Vui lòng nạp thêm Credit hoặc chờ chu kỳ mới.',
        'en': 'Your current research token limit has been reached. Please top up Credits or wait for the next reset.',
        'fr': 'Votre limite de jetons actuelle est atteinte. Veuillez recharger vos crédits.',
        'de': 'Ihr aktuelles Token-Limit wurde erreicht. Bitte laden Sie Credits auf.',
        'zh': '已达到当前研究 Token 上限，请充值积分或等待重置。',
        'es': 'Se alcanzó tu límite actual de tokens. Recarga créditos para continuar.',
    },
    'SERVICE_BUDGET_REACHED': {
        'vi': 'Hệ thống đã chạm giới hạn ngân sách nghiên cứu tạm thời. Vui lòng thử lại sau.',
        'en': 'The current research budget has been reached. Please try again later.',
        'fr': 'Le budget de recherche actuel est atteint. Veuillez réessayer plus tard.',
        'de': 'Das aktuelle Forschungsbudget wurde erreicht. Bitte versuchen Sie es später erneut.',
        'zh': '当前研究预算已达上限，请稍后重试。',
        'es': 'Se alcanzó el presupuesto de investigación actual. Inténtalo más tarde.',
    },
}


def localize_credit_error(code: str | None, fallback_message: str, language: str = 'en') -> str:
    """Return user-language message for credit/token/budget denial codes."""
    lang = (language or 'en').strip().lower().split('-')[0]
    table = _CREDIT_ERROR_TRANSLATIONS.get(str(code or '').upper())
    if table:
        return table.get(lang, table['en'])
    cleaned = (fallback_message or '').replace('Research Credits', 'Credits').strip()
    return cleaned or table['en'] if table else (cleaned or 'The research service could not complete this question. Please retry.')


def public_run_error(reason, error=None, language='en'):
    """Actionable transport messages without raw requests, credentials or model prose."""
    status_code = getattr(error, 'status_code', None)
    if status_code in (402, 429):
        detail = getattr(error, 'detail', None)
        if isinstance(detail, dict):
            code = detail.get('code')
            msg = str(detail.get('message') or '').strip()
            if code == 'INSUFFICIENT_CREDITS' and detail.get('exhausted') is False:
                return localize_credit_error('CREDIT_SHORTFALL', msg, language)
            if code == 'ROLLING_TOKEN_LIMIT':
                window = str(detail.get('quota_window') or '').lower()
                if detail.get('exhausted') is False:
                    labels = {'vi': ('khung giờ hiện tại (5 giờ)', 'tuần hiện tại'), 'en': ('5-hour', 'weekly')}
                    label = labels.get((language or 'en').split('-')[0].lower(), ('5h', '7d'))[window == '7d']
                    return localize_credit_error('WINDOW_SHORTFALL', msg, language).format(window=label)
                return localize_credit_error('ROLLING_TOKEN_LIMIT_7D' if window == '7d' else 'ROLLING_TOKEN_LIMIT_5H', msg, language)
            if code in _CREDIT_ERROR_TRANSLATIONS or code == 'ACCOUNT_RECONCILIATION_REQUIRED':
                effective_code = 'INSUFFICIENT_CREDITS' if code == 'ACCOUNT_RECONCILIATION_REQUIRED' else code
                return localize_credit_error(effective_code, msg, language)
            if code in ('USER_DAILY_TOKEN_LIMIT', 'USER_MONTHLY_TOKEN_LIMIT'):
                return localize_credit_error('TOKEN_LIMIT_REACHED', msg, language)
            if code in ('DAILY_AGENT_TURNS_LIMIT', 'DAILY_NEW_INDEXES_LIMIT', 'DAILY_SEMANTIC_RETRIEVALS_LIMIT'):
                return localize_credit_error('ROLLING_TOKEN_LIMIT', msg, language)
            if msg:
                return msg.replace('Research Credits', 'Credits').strip()
        if isinstance(detail, str) and detail.strip():
            return detail.replace('Research Credits', 'Credits').strip()
    kind=normalize_provider_error(error) if error is not None else ''
    if kind in {'provider_unavailable', 'provider_empty_response', 'provider_incomplete_stream'}:
        return 'The research service is temporarily unavailable. Please retry later.'
    if kind=='authentication_error':
        return 'The research service is temporarily unavailable. Please contact support.'
    if kind=='rate_limit_429':
        return 'The research service is busy. Please retry later.'
    if kind=='provider_timeout':
        return 'The research service did not finish in time. Please retry.'
    if getattr(error,'finish_reason',None) in {'length','max_tokens'}:
        return ('Dịch vụ nghiên cứu chưa hoàn tất việc kiểm chứng câu trả lời. Vui lòng thử lại.'
                if language == 'vi' else 'The research service could not finish checking the answer. Please try again.')
    if reason=='budget_limited':
        return 'There is not enough time or token budget to check this answer. Ask a narrower question or start a new chat.'
    if reason=='context_ineligible':
        return 'The complete paper does not fit the configured context limit.'
    if reason=='retrieval_error':
        return 'Paper evidence retrieval failed. Please retry or analyze the paper again.'
    if reason=='verification_error':
        return 'The answer could not be verified against its sources. Please retry.'
    if kind=='malformed_output':
        return 'The answer could not be processed. Please retry.'
    return 'The research service could not complete this question. Please retry.'


async def stream_bounded(router, client, messages, deadline, on_delta=None, output_token_cap=None, stage="stream", enable_reasoning=None, reasoning_budget_tokens=None):
    """Stream progressive Markdown output while enforcing deadlines, retries, token budgets, and usage accounting."""
    import asyncio
    import time
    from backend.app.core.http import retry_delay

    limits = router.settings.limits
    emitted_any_delta = False

    def _wrapped_on_delta(piece, acc):
        nonlocal emitted_any_delta
        if piece:
            emitted_any_delta = True
        if on_delta:
            return on_delta(piece, acc)
        return None

    for attempt_idx in range(3):
        remaining = deadline - time.monotonic()
        estimated = estimate_input_tokens(messages)
        if remaining <= 0 or router.llm_attempt_count() >= limits.max_provider_attempts:
            raise RuntimeError("Turn deadline or attempt budget exhausted")
        _, max_tokens, reasoning_on, reasoning_effort, reasoning_budget = _resolve_stage_token_budgets(
            router, estimated, stage, output_token_cap, enable_reasoning=enable_reasoning,
            reasoning_budget_tokens=reasoning_budget_tokens,
        )
        model = router.get_active_model()
        timeout = min(remaining, limits.model_timeout_seconds)
        started = time.monotonic()
        optional_kwargs = {
            "on_delta": _wrapped_on_delta if on_delta else None,
            "max_tokens": max_tokens,
            "enable_reasoning": reasoning_on if reasoning_on else None,
            "reasoning_effort": reasoning_effort if reasoning_on else None,
            "reasoning_budget_tokens": reasoning_budget if (reasoning_on and reasoning_budget > 0) else None,
            "timeout_seconds": timeout if reasoning_on else None,
            "_caller_retries": True,
        }
        try:
            call_kwargs = _filter_supported_kwargs(client.stream_markdown, optional_kwargs)
            # Keep provider cancellation metadata on the caller's exception.
            async with asyncio.timeout(timeout):
                result = await client.stream_markdown(model=model, messages=messages, **call_kwargs)
            break
        except asyncio.CancelledError as cancelled:
            elapsed = time.monotonic() - started
            denied = _is_admission_denied(cancelled)
            router.record_attempt_failure("budget_or_cancelled" if denied else "cancelled")
            attempt = router.attempts[-1]
            attempt.billing_attempt_id = _billing_attempt_id(cancelled)
            attempt.admission_denied = denied
            attempt.stage = stage
            attempt.reasoning_enabled = reasoning_on
            attempt.elapsed_seconds = elapsed
            attempt.latency_ms = elapsed * 1000.0
            if denied:
                attempt.input_tokens = 0
                attempt.output_tokens = 0
                attempt.usage_estimated = False
            else:
                attempt.input_tokens = estimated
                attempt.output_tokens = max_tokens
                attempt.usage_estimated = True
            router.usage_estimated = any(a.usage_estimated for a in router.attempts)
            raise
        except Exception as err:
            elapsed = time.monotonic() - started
            is_admission_denied = _is_admission_denied(err)
            category = normalize_provider_error(err)
            router.handle_attempt_failure(category, deadline - time.monotonic())
            attempt = router.attempts[-1]
            attempt.stage = stage
            attempt.billing_attempt_id = _billing_attempt_id(err)
            attempt.admission_denied = is_admission_denied
            attempt.reasoning_enabled = bool(getattr(err, "reasoning_enabled", reasoning_on))
            attempt.reasoning_content_present = bool(getattr(err, "reasoning_content_present", False))
            attempt.elapsed_seconds = elapsed
            attempt.latency_ms = elapsed * 1000.0
            if is_admission_denied:
                attempt.input_tokens = 0
                attempt.output_tokens = 0
                attempt.usage_estimated = False
            else:
                attempt.input_tokens = estimated
                attempt.output_tokens = max_tokens
                attempt.usage_estimated = True
                observed = getattr(err, "usage", None)
                if observed and observed.get("input_tokens") and observed.get("output_tokens") is not None:
                    attempt.input_tokens = observed["input_tokens"]
                    attempt.output_tokens = observed["output_tokens"]
                    attempt.cached_tokens = int(observed.get("cached_tokens") or 0)
                    attempt.reasoning_tokens = int(observed.get("reasoning_tokens") or 0)
                    attempt.usage_estimated = bool(observed.get("usage_estimated", False))
            attempt.finish_reason = getattr(err, "finish_reason", None)
            attempt.returned_model = getattr(err, "returned_model", None)
            router.usage_estimated = any(a.usage_estimated for a in router.attempts)
            transient = is_transient_provider_error(category)
            incomplete_reasoning = bool(reasoning_on and category in {"provider_timeout", "truncated_output"} and not emitted_any_delta)
            delay = 0.0 if (incomplete_reasoning and _provider_response(err) is None) else retry_delay(_provider_response(err), attempt_idx, maximum=8.0)
            if (
                attempt_idx >= 2
                or emitted_any_delta
                or getattr(err, "emitted_visible", False)
                or is_admission_denied
                or not (transient or incomplete_reasoning)
                or router.llm_attempt_count() >= limits.max_provider_attempts
                or delay is None
                or time.monotonic() + delay + 5 >= deadline
            ):
                raise
            if incomplete_reasoning:
                enable_reasoning = False
            if delay > 0:
                await asyncio.sleep(delay)

    elapsed = time.monotonic() - started
    raw_usage = result.get("usage") or {}
    details = result.get("usage_details") if isinstance(result.get("usage_details"), dict) else {}
    in_tok = int(raw_usage.get("input_tokens") or 0)
    out_tok = int(raw_usage.get("output_tokens") or 0)
    estimated_usage = bool(result.get("usage_estimated", False))
    if in_tok <= 0:
        in_tok = estimated
        estimated_usage = True
    if out_tok < 0:
        out_tok = max_tokens
        estimated_usage = True
    router.usage_estimated |= estimated_usage
    router.record_success(in_tok, out_tok)
    attempt = router.attempts[-1]
    attempt.billing_attempt_id = result.get('billing_attempt_id')
    attempt.cached_tokens = int(details.get("cached_tokens") or 0)
    attempt.reasoning_tokens = int(details.get("reasoning_tokens") or 0)
    attempt.reasoning_enabled = bool(result.get("reasoning_enabled", reasoning_on))
    attempt.reasoning_content_present = bool(result.get("reasoning_content_present", False))
    attempt.stage = stage
    attempt.returned_model = result.get("returned_model")
    attempt.finish_reason = result.get("finish_reason")
    attempt.elapsed_seconds = elapsed
    attempt.latency_ms = float(result.get("latency_ms") or (elapsed * 1000.0))
    attempt.usage_estimated = estimated_usage
    if sum(a.input_tokens + a.output_tokens for a in router.attempts) >= router.token_budget:
        router.budget_exhausted = True
    return result
