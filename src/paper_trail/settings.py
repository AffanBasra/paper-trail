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

# A value read with less confidence than this sends its document to human review.
REVIEW_CONFIDENCE = 0.8

# An answer says it is unsure first when at least this share of a number rests on data that
# is in review or read with low confidence (doubt.py).
DOUBT_SHARE = 0.05

# Without these a document cannot be checked or matched, so it goes to review.
REQUIRED_FIELDS = {
    "invoice": ["supplier_name", "invoice_date", "total"],
    "po": ["po_number", "supplier_name"],
    "grn": ["grn_number", "po_number"],
}

# Rough token counts per document for the cost estimate printed before a paid run.
EST_PROMPT_TOKENS = 1500  # instructions + JSON schema
EST_OUTPUT_TOKENS = 1500

# The analyst agent (Claude Agent SDK). It answers through safe-warehouse-mcp only.
AGENT_MODEL = "claude-sonnet-5-5"
AGENT_MAX_TURNS = 25  # tool calls + replies before it must give its answer

# The eval judge (judge.py) grades only question-backs and refusals; cheap is enough.
JUDGE_MODEL = "claude-haiku-5-5"

# The web app's Ask and Upload run on the visitor's own key; these cap them per server per day
# and keep one upload small enough to read in about a minute.
WEB_DAILY_ASKS = 200
WEB_DAILY_UPLOADS = 100
WEB_MAX_UPLOAD_MB = 10
WEB_MAX_UPLOAD_PAGES = 5

# OpenRouter, for visitors who bring an OpenRouter key instead of an Anthropic one. Its
# OpenAI-style API reads documents; its Anthropic-style API runs the agent. The default is a
# free open-weight model that supports structured outputs and tools (OpenRouter models API,
# checked 2026-12-09; free models come and go, so visitors can type another).
OPENROUTER_OPENAI_URL = "https://openrouter.ai/api/v1"
OPENROUTER_ANTHROPIC_URL = "https://openrouter.ai/api"
OPENROUTER_DEFAULT_MODEL = "google/gemma-4-31b-it:free"
# Tried in order when the chosen model's provider fails (free tiers are often rate-limited).
# Different providers from the default, all free with structured outputs (checked 2026-12-09).
OPENROUTER_FALLBACK_MODELS = ["nvidia/nemotron-3.5-super-vl:free", "meta/muse-ember-1.1:free"]
