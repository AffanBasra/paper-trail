"""Business settings for Ravi Distribution. One place, so they are easy to find and change.

Tax law values live in config/pk_tax_rules.toml instead, with their sources.
"""

# An invoice price may be this much above the PO price before it counts as an overcharge.
PRICE_TOLERANCE_PERCENT = 2

# A supplier name on a document matches a known supplier at or above this similarity (0-1).
SUPPLIER_NAME_MATCH = 0.85

# An invoice line matches a PO line at or above this description similarity (0-1).
LINE_DESCRIPTION_MATCH = 0.6
