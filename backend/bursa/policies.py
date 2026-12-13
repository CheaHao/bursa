"""Versioned business-income policies, seeded from docs/sc-current-methodology.md.

These paraphrase SC publications for screening support; they are not SAC rulings.
`requires_review` marks a policy whose applicability or source mapping is unresolved:
any classification that uses it stays `needs_review` until a person decides.
"""

POLICY_SET = "sc-business-income-2026-12-11"

_UNRESOLVED_DATE = ("The resolution states a meeting date but no financial-year commencement date. "
                    "A reviewer must decide whether it applies to this report's period.")

POLICIES = [
    # Benchmark and denominator
    {"id": "SC-BI-BENCHMARK", "kind": "benchmark", "title": "Business-income benchmark",
     "rule": "Assessed non-compliant income / group total income x 100 must be below 5% (strict).",
     "threshold_percent": "5", "applies_from_fye": "2025-12-31", "factor": None, "requires_review": False,
     "source": "S1; S4 printed pp. 2-4",
     "note": "Single 5% benchmark for financial years ending on or after 31 December 2025. Earlier years need the historical method."},
    {"id": "SC-BI-DENOMINATOR", "kind": "denominator", "title": "Group total income",
     "rule": "Group total income includes revenue, other income and share of profit. Do not use revenue alone or profit before tax.",
     "components": ["revenue", "other_income", "share_of_profit"], "factor": None, "requires_review": False,
     "source": "S3 printed p. 2", "note": "Confirm consolidation and income composition for each report."},
    # Permissible income
    {"id": "SC-BI-PERMISSIBLE", "kind": "category", "title": "Permissible income",
     "rule": "Income from activities not in a non-compliant category, with evidence of what it is.",
     "factor": "0", "requires_review": False, "source": "S1", "note": "Unclear activities stay unresolved rather than defaulting here."},
    # General non-compliant categories (factor 1: the whole income stream)
    {"id": "SC-BI-CONVENTIONAL-FINANCE", "kind": "category", "title": "Conventional banking, lending and insurance",
     "rule": "Income from conventional banking, lending or insurance.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-GAMBLING", "kind": "category", "title": "Gambling", "rule": "Income from gambling.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-ALCOHOL", "kind": "category", "title": "Alcohol-related operations", "rule": "Income from alcohol-related operations.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-PORK", "kind": "category", "title": "Pork-related operations", "rule": "Income from pork-related operations.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-NONHALAL-FB", "kind": "category", "title": "Non-halal food and beverage",
     "rule": "Income from non-halal F&B, including F&B without halal certification. Food companies need JAKIM or JAKIM-recognised certification.",
     "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-TOBACCO", "kind": "category", "title": "Tobacco and vaping", "rule": "Income from tobacco products, cigarettes, vaping products and associated operations.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-INTEREST", "kind": "category", "title": "Conventional interest",
     "rule": "Conventional interest receipts, including court or arbitration awards and late-payment or penalty receipts.",
     "factor": "1", "requires_review": False, "source": "S1",
     "note": "Distinguish Islamic profit from conventional interest; if the report does not say which, leave it unresolved."},
    {"id": "SC-BI-NONCOMPLIANT-INVESTMENT", "kind": "category", "title": "Distributions from non-compliant investments",
     "rule": "Dividends and other distributions from non-compliant investments.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-ENTERTAINMENT", "kind": "category", "title": "Non-compliant entertainment", "rule": "Entertainment activities inconsistent with Shariah.", "factor": "1", "requires_review": False, "source": "S1", "note": ""},
    {"id": "SC-BI-SHARE-DEALING", "kind": "category", "title": "Share dealing and brokerage",
     "rule": "S1: share-dealing and brokerage. S2 (Nov 2026 list): dealing in non-compliant shares and conventional brokerage.",
     "factor": "1", "requires_review": True, "source": "S1; S2 printed p. 4",
     "note": "The two sources word this differently. A reviewer must confirm the mapping; securities trading is not automatically non-compliant."},
    {"id": "SC-BI-NONCOMPLIANT-RENT", "kind": "category", "title": "Rent from non-compliant uses",
     "rule": "Rental income attributable to non-compliant uses of the property.", "factor": "1", "requires_review": False, "source": "S1",
     "note": "Cinema tenants and uncertified F&B tenants have their own treatments below."},
    # Activity-specific treatments
    {"id": "SC-BI-CINEMA-TICKETS", "kind": "treatment", "title": "Cinema ticket receipts (operator)",
     "rule": "65% of movie ticket receipts are non-compliant income.", "factor": "0.65", "requires_review": True,
     "source": "S5, 296th SAC meeting, 13 Nov 2025", "note": _UNRESOLVED_DATE},
    {"id": "SC-BI-CINEMA-FB", "kind": "treatment", "title": "Cinema counter F&B without halal certification",
     "rule": "Income from cinema-counter F&B lacking halal certification, or from uncertified suppliers.", "factor": "1", "requires_review": True,
     "source": "S5, 296th SAC meeting, 13 Nov 2025", "note": _UNRESOLVED_DATE},
    {"id": "SC-BI-CINEMA-ADS", "kind": "treatment", "title": "Cinema on-screen advertising for non-compliant activities",
     "rule": "Income from on-screen advertisements involving non-compliant activities.", "factor": "1", "requires_review": True,
     "source": "S5, 296th SAC meeting, 13 Nov 2025", "note": _UNRESOLVED_DATE},
    {"id": "SC-BI-RENT-CINEMA-TENANT", "kind": "treatment", "title": "Rent from cinema tenants (landlord)",
     "rule": "65% of rent from cinema tenants is non-compliant income. Distinct from the operator's ticket receipts.", "factor": "0.65", "requires_review": True,
     "source": "S6, 301st SAC meeting, 7 May 2026", "note": _UNRESOLVED_DATE},
    {"id": "SC-BI-RENT-FB-HALAL-SOURCED", "kind": "treatment", "title": "Rent from uncertified F&B tenant: no alcohol, halal sourcing confirmed",
     "rule": "Excluded from non-compliant rental income. Confirmation needs documented representations or verifiable evidence.", "factor": "0", "requires_review": True,
     "source": "S7, 299th SAC meeting, 12 Feb 2026", "note": _UNRESOLVED_DATE},
    {"id": "SC-BI-RENT-FB-UNCONFIRMED", "kind": "treatment", "title": "Rent from uncertified F&B tenant: no alcohol, sourcing not confirmed",
     "rule": "Included as non-compliant rental income.", "factor": "1", "requires_review": True,
     "source": "S7, 299th SAC meeting, 12 Feb 2026", "note": _UNRESOLVED_DATE},
    {"id": "SC-BI-RENT-FB-ALCOHOL", "kind": "treatment", "title": "Rent from uncertified F&B tenant serving alcohol",
     "rule": "Included as non-compliant rental income, whether or not sourcing is confirmed.", "factor": "1", "requires_review": True,
     "source": "S7, 299th SAC meeting, 12 Feb 2026", "note": _UNRESOLVED_DATE},
]

BY_ID = {p["id"]: p for p in POLICIES}
CLASSIFYING = {p["id"] for p in POLICIES if p["kind"] in {"category", "treatment"}}
