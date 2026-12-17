"""Remove operational metadata at public response boundaries, preserving scientific text."""
import re

PRIVATE_KEYS = {'serving_model','provider_operations','model','returned_model','provider',
                'system_fingerprint','api_url','upstream_url','cost_usd','cost_vnd',
                'actual_api_cost_usd','pricing_snapshot_id','verification_trace',
                'error_type','traceback','exception','api_key'}
OPERATIONAL = {'retrieval_fallback_reason','fallback_reason'}
_SENSITIVE_ERROR_RE = re.compile(
    r'https?://|api[_-]?key|secret|traceback|exception|sqlite|bearer|\b(?:chat_model|api_key|gemini|openai|referencecloud|upstream)\b|\b(?:401|403|500|502|503|504)\b',
    re.I,
)


def public_payload(value):
    if isinstance(value, list):
        return [public_payload(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if isinstance(key, str) and (
            key.lower() in PRIVATE_KEYS
            or key.lower().endswith(('_api_key', '_api_url', '_model', '_endpoint'))
            or key.lower() in {'main_key', 'main_url', 'authorization'}
        ):
            continue
        if key in OPERATIONAL and item:
            item = 'The request could not be completed. Please try again.'
        if key in {'error', 'error_message'} and isinstance(item, str) and item and _SENSITIVE_ERROR_RE.search(item):
            item = 'The request could not be completed. Please try again.'
        if key == 'message' and isinstance(item, str) and _SENSITIVE_ERROR_RE.search(item):
            item = 'Processing the research request.'
        result[key] = public_payload(item)
    return result
