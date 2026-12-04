"""Business settings for Ravi Distribution. One place, so they are easy to find and change.

Tax law values live in config/pk_tax_rules.toml instead, with their sources.
"""

# An invoice price may be this much above the PO price before it counts as an overcharge.
PRICE_TOLERANCE_PERCENT = 2

# A supplier name on a document matches a known supplier at or above this similarity (0-1).
SUPPLIER_NAME_MATCH = 0.85

# An invoice line matches a PO line at or above this description similarity (0-1).
LINE_DESCRIPTION_MATCH = 0.6

# Which model reads the documents. Any provider in extract.PROVIDERS works; override with
# the EXTRACT_PROVIDER / EXTRACT_MODEL env vars (and OPENAI_BASE_URL for a local server).
EXTRACT_PROVIDER = "anthropic"
EXTRACT_MODEL = "claude-haiku-5-5"

# USD per million tokens (input, output). Source: Anthropic pricing, checked 2026-12-03.
# Models not listed (e.g. a local Ollama model) are reported with an unknown cost.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}
