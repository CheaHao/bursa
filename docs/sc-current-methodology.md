# SC Malaysia: current Shariah screening methodology

Recorded and checked: **11 December 2026 (Asia/Kuala_Lumpur)**.

Scope: securities of companies listed on Bursa Malaysia. This is a sourced project reference, paraphrased from SC publications; it is not a new SAC ruling. Separate implementation decisions appear at the end.

**Application scope:** the current POC implements business-income screening only (sections 2 and 5, with applicable authority and interpretation notes). Financial-position ratios and the broader qualitative assessment remain reference context. An application pass means a business-income-screen pass, not an overall Shariah compliance classification. See the [application plan](shariah-screening-plan.md).

## 1. Authority and assessment structure

The Shariah Advisory Council (SAC) determines classifications with support from Securities Commission Malaysia (SC). Reviews use audited annual accounts, screening disclosures, company enquiries and other accepted evidence. Company reviews occur annually; public lists are released on the last Friday of May and November. The latest list inspected here is effective **27 November 2026**. [S2, printed p. 2]

Assessment includes business-income screening, financial-position ratios and qualitative consideration. A numerical pass does not remove qualitative assessment. [S1; S2, printed p. 4]

## 2. Business-income screening

```text
Business ratio = assessed non-compliant income / group total income × 100
Required result: < 5%
```

Income categories to investigate, condensed from the general methodology:

- Lending/banking and insurance conducted conventionally.
- Gambling, alcohol-related operations and pork-related operations.
- Non-halal F&B, including uncertified F&B.
- Tobacco products, cigarettes, vaping products and associated operations.
- Conventional interest receipts, including court/arbitration awards and late-payment or penalty receipts.
- Distributions from non-compliant investments.
- Entertainment inconsistent with Shariah.
- Share-dealing, brokerage and cinema operations.
- Rent attributable to non-compliant uses.
- Further categories designated by SAC.

For food manufacturing, processing and marketing companies, certification must come from JAKIM or a body it recognises. [S1]

**Source wording difference:** S1 uses broad share-dealing/brokerage labels. The newer list narrows these to dealing in non-compliant shares and conventional brokerage. Preserve this difference for policy mapping rather than treating all securities trading as automatically prohibited. [S2, printed p. 4]

### Denominator and effective dates

Group income includes revenue, other income and share of profit; do not substitute revenue alone. The SAC's 11 July 2024 resolution removed profit before tax as a denominator and adopted total income for the May 2025 list announcement. [S3, printed p. 2]

The single 5% business benchmark replaces the former 5%/20% approach for listed companies with **financial years ending on or after 31 December 2025**. Its rationale permits mixed activities only where the primary activities are permissible and non-permissible income remains limited. Historical assessments require the applicable historical method. [S4, printed pp. 2-4]

## 3. Financial-position screening

| Rule ID | Calculation | Excluded from numerator | Required result |
| --- | --- | --- | --- |
| SC-FIN-CASH | Conventional cash and cash equivalents / total assets × 100 | Balances in Islamic accounts/instruments | < 33% |
| SC-FIN-DEBT | Interest-bearing borrowings / total assets × 100 | Islamic financing and sukuk | < 33% |

The cash-equivalent wording is explicit in S1; S2 describes cash. These are two independent checks, not a combined allowance. [S1; S2, printed p. 4]

The 49% borrowing allowance published for **unlisted MSMEs** belongs to a different scope; it is not the listed-company debt benchmark. [S8, 303rd-meeting entry]

## 4. Qualitative consideration

SAC also considers how the company's activities are perceived publicly and their image under Islamic teachings. The cited methodology does not assign this a numerical score. Record the finding and supporting material separately from the calculated ratios. [S2, printed p. 4]

## 5. Activity-specific income treatments

These rules determine amounts entering the non-compliant-income numerator. Their percentages are **not additional company-level pass thresholds**.

### 5.1 Cinema operator revenue

Resolution: **296th SAC meeting, 13 November 2025**.

| Revenue component | Amount included as non-compliant income |
| --- | --- |
| Movie ticket receipts | 65% of ticket receipts |
| Cinema-counter F&B lacking halal certification or obtained from suppliers without halal certification | Income from the affected sales |
| On-screen advertisements involving non-compliant activities | Income from the affected advertisements |

Combine these amounts with any other non-compliant income, then apply the business-income ratio. The ticket allocation is reviewed every three years from the resolution's issuance date. [S5, printed pp. 3-4]

### 5.2 Property rental from cinema tenants

Resolution: **301st SAC meeting, 7 May 2026**.

Include **65% of rent from cinema tenants** in the PLC's non-compliant income. The allocation is subject to three-year reviews aligned with the cinema-ticket assessment. Apply this to the landlord's rental stream; keep it distinct from the operator's ticket receipts. [S6, printed pp. 2, 6]

### 5.3 Property rental from F&B tenants without halal certification

Resolution: **299th SAC meeting, 12 February 2026**.

| Tenant circumstances | Rental-income treatment |
| --- | --- |
| No alcohol served; evidence confirms ingredients come exclusively from halal-certified suppliers | Exclude rent from non-compliant rental income |
| No alcohol served; that sourcing confirmation is absent | Include rent as non-compliant income |
| Alcohol served, whether or not sourcing is confirmed | Include rent as non-compliant income |

Confirmation requires documented representations or verifiable evidence, such as declarations, contractual commitments or supplier certification. This treatment classifies rental income; it does not certify the tenant's food as halal. [S7, printed pp. 2-4]

The three activity-specific documents above state meeting dates. Their operative passages do not specify a separate financial-year commencement date. Do not infer historical applicability solely from meeting dates; resolve it before historical automation.

## 6. Implementation interpretation register

The following are proposed POC handling decisions, **not statements of SC policy**:

| Topic | Proposed handling / unresolved question |
| --- | --- |
| Exact boundaries | Strict comparisons: a result equal to 5% or 33% does not meet the stated requirement |
| Rounding | Compare decimal values before display rounding; confirm formal precision conventions |
| Missing evidence | Return an unresolved assessment; do not invent zero balances or income |
| Nonpositive denominator | Escalate for approved treatment; do not divide or automatically classify |
| Accounting mapping | Confirm consolidation, eliminations, income composition and relevant balance-sheet lines |
| Overlapping categories | Retain source-level allocations and prevent double counting |
| Historical applicability | Retain fiscal year, assessment date, policy version and rule-specific applicability |
| Qualitative outcome | Require a recorded review; do not infer it from ratios |
| Instruments | Confirm separate requirements before extending ordinary-share screening to other instruments |

All assessed amounts should retain their original document, reporting period, page/table reference, unit, currency and any reviewer correction. Store both the source wording and its approved implementation mapping.

## 7. Official source register

All links below were inspected on 11 December 2026. Page references above are printed PDF page numbers, not zero-based indexes. These are live links; no immutable source snapshots have been archived in this repository.

| ID | Official source |
| --- | --- |
| S1 | [SC general screening methodology](https://www.sc.com.my/development/icm/shariah-compliant-securities/shariah-compliant-securities-screening-methodology) |
| S2 | [SAC securities list, 27 November 2026](https://www.sc.com.my/api/documentms/download.ashx?id=4a6a5978-297e-491b-a50f-f2ffd6ea36c6) |
| S3 | [281st meeting: total-income denominator](https://www.sc.com.my/api/documentms/download.ashx?id=544e38bd-9cc4-4f1f-bcec-47bb92edee6d) |
| S4 | [288th/296th meetings: single business benchmark](https://www.sc.com.my/api/documentms/download.ashx?id=9043d9d8-5ecf-400f-86ea-d4f5d22edae9) |
| S5 | [296th meeting: cinema revenue](https://www.sc.com.my/api/documentms/download.ashx?id=7e05ce29-546c-4f00-99fe-fe96c6bcf7d3) |
| S6 | [301st meeting: cinema-tenant rent](https://www.sc.com.my/api/documentms/download.ashx?id=0ebc0348-d21e-4e10-bade-2e16af6939bf) |
| S7 | [299th meeting: uncertified F&B-tenant rent](https://www.sc.com.my/api/documentms/download.ashx?id=eb9593be-b97f-42d5-a228-38a82f963704) |
| S8 | [SAC resolutions index](https://www.sc.com.my/development/icm/shariah/resolutions-of-the-shariah-advisory-council-of-the-sc) |
