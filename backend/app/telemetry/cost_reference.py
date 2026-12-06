"""Admin cost reference. Rates supplied by the operator, not invoice evidence.

Billing keeps its existing immutable reservation snapshots and rounding rules.
Exact aliases only: an arbitrary suffix or a generic provider is not evidence.
"""
from decimal import Decimal

VERSION = 'reference-supplied-2026-12-04-v1'
# model, cached input, input, output, verified wire aliases
REFERENCE_RATES = (
    ('chat-model-alt', '0.003', '0.28', '1.20', ('chat_model/chat_model-v4.1-flash',)),
    ('chat-model', '0.05', '0.45', '3.20', ('chat-model',)),
    ('vision-model', '0.05', '0.14', '0.40', ('google/vision_model-4-26b-a4b-it',)),
    ('embedding-model', None, '0.022', '0', ('embedding-model',)),
    ('reranker-model', None, '0.022', '0', ('reranker-model', 'reranker-model')),
)
ALIASES = {alias.lower(): row[0] for row in REFERENCE_RATES for alias in (row[0], *row[4])}


def canonical_model(model):
    return ALIASES.get((model or '').strip().lower(), (model or 'unknown').strip())


def token_parts(incoming, outgoing, cached=0, reasoning=0):
    incoming, outgoing = max(0, int(incoming or 0)), max(0, int(outgoing or 0))
    cached, reasoning = min(incoming, max(0, int(cached or 0))), min(outgoing, max(0, int(reasoning or 0)))
    return {'uncached_input': incoming-cached, 'cached_input': cached,
            'visible_output': outgoing-reasoning, 'reasoning_output': reasoning}


def decimal_cost(incoming, outgoing, cached, input_rate, cached_rate, output_rate):
    parts = token_parts(incoming, outgoing, cached)
    rate = Decimal(str(input_rate))
    cache = Decimal(str(cached_rate)) if cached_rate is not None else rate
    return (Decimal(parts['uncached_input'])*rate + Decimal(parts['cached_input'])*cache +
            Decimal(max(0, int(outgoing or 0)))*Decimal(str(output_rate))) / Decimal(1_000_000)
