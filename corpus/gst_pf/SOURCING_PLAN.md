# GST/PF Corpus Sourcing Plan

Corpus cutoff: `CORPUS_CUTOFF_DATE = "2025-12-31"` (defined in `app/config.py`; the same value is shown in `README.md`). Documents dated after the cutoff are rejected by `scripts/validate_manifest.py`.

## Target counts

| category | target | source |
|---|---:|---|
| gst_notification | 40 | cbic.gov.in |
| gst_circular | 40 | cbic.gov.in |
| gst_council_minute | 15 | gstcouncil.gov.in |
| epfo_circular | 40 | epfindia.gov.in |
| hsn_table | 25 | cbic.gov.in (structured CSV/JSON) |
| pf_rule | 20 | epfindia.gov.in / EPF Act 1952 rules |
| **total** | **180** | |

We keep the suggested split unchanged: 180 documents is inside the required 150–250 range and leaves room to compensate if a source is unavailable without exceeding 250. **Subprompt 2 completion counts (all targets met):** 40 `gst_notification`, 40 `gst_circular`, 15 `gst_council_minute`, 40 `epfo_circular`, 25 `hsn_table`, 20 `pf_rule` = **180 documents** (155 `raw/<doc_id>.txt` plus 25 `hsn/<doc_id>.json`; `hsn_rates.json` has 50 entries covering 25 codes × 2 effective dates). Replacements for unusable source documents were drawn from the same reachable official-source categories, so the balance stayed at target and no compensation across categories was needed.

## Named endpoint URLs

Index URLs below were checked at scaffolding time (2026-12-19) and returned HTTP 200. No documents were fetched. Item-level listing endpoints will be resolved in Subprompt 2; each row in `manifest.csv` will carry its exact `source_url`.

| Source | Material | Endpoint URL | Status |
|---|---|---|---|
| cbic.gov.in | GST notifications, circulars, HSN tables | https://www.cbic.gov.in/ | Index reachable; category listing/HSN export endpoints: to be resolved in Subprompt 2 |
| gstcouncil.gov.in | GST Council minutes | https://gstcouncil.gov.in/ | Index reachable; minutes listing endpoint: to be resolved in Subprompt 2 |
| epfindia.gov.in | EPFO circulars and EPF rules | https://www.epfindia.gov.in/ | Index reachable; circulars/rules listing endpoints: to be resolved in Subprompt 2 |

## Unavailable sources

If a named source or endpoint is unreachable in Subprompt 2, do not fabricate substitutes:

1. Record the source, attempted URL, date/time, and failure mode under this heading.
2. Compensate from the remaining reachable sources so the final total stays within 150–250 documents, preferring categories that are least covered and keeping the 40/40/15/40/25/20 balance as close as possible.
3. Update this plan and the target table with the adjusted counts, and note the affected categories.

Unavailable sources recorded so far: none at the source-index level (all three index URLs were reachable on 2026-12-19). Individual candidate documents that were unreachable or had no extractable text during Subprompt 2 fetching (2026-12-19) were excluded and replaced with reachable, text-bearing documents from the same official sources; no licensed or fabricated substitutes were used.

### CBIC GST notifications and circulars

The `taxinformation.cbic.gov.in` content-page listing and `/content/pdf/` document endpoint were reachable, but the following candidate PDFs were image-only scans with zero extractable text (verified with pypdf on 2026-12-19):

- Notification `1010490` (Notification No. 18/2025-Central Tax (Rate) dated 2025-10-24): page `https://taxinformation.cbic.gov.in/content-page/explore-notification/1010490`; PDF `https://taxinformation.cbic.gov.in/content/pdf/tax_repository/gst/notifications/18-2025-CTR-Eng.pdf` — 1 page, 0 extractable characters. Replaced in the 40-notification set by `1010258` from the same listing.
- Circular `1003265` (Circular No. 247/04/2025-GST dated 2025-02-14): page `https://taxinformation.cbic.gov.in/content-page/explore-circulars/1003265`; PDF `https://taxinformation.cbic.gov.in/content/pdf/tax_repository/gst/circulars/Circular-No-247-04-2025.pdf` — 4-page Sharp scanned image PDF, 0 extractable characters.
- Circular `1003223` (Circular No. 228/22/2024-GST dated 2024-07-15): page `https://taxinformation.cbic.gov.in/content-page/explore-circulars/1003223`; PDF `https://taxinformation.cbic.gov.in/content/pdf/tax_repository/gst/circulars/Circular-No-228-2024.pdf` — 7 pages, 0 extractable characters.
- Circular `1003224` (Circular No. 229/23/2024-GST dated 2024-07-15): page `https://taxinformation.cbic.gov.in/content-page/explore-circulars/1003224`; PDF `https://taxinformation.cbic.gov.in/content/pdf/tax_repository/gst/circulars/Circular-No-229-2024.pdf` — 3 pages, 0 extractable characters.

The three circulars were replaced in the 40-circular set by `1003252`, `1003199` and `1003200` from the same CBIC listing.

### GST Council minutes

The GST Council meetings page linked 35th, 28th and 25th meeting minutes, but those URLs returned HTTP 404 on 2026-12-19:

- 35th GST Council Meeting: `https://gstcouncil.gov.in/sites/default/files/Agenda/Signed-Minutes-35th-GST-Council-Meeting.pdf` — HTTP 404.
- 28th GST Council Meeting: `https://gstcouncil.gov.in/sites/default/files/Minutes/Signed-Minutes-28th-GST-Council-Meeting.pdf` — HTTP 404.
- 25th GST Council Meeting: `https://gstcouncil.gov.in/sites/default/files/Minutes/Signed-Minutes-25th-GST-Council-Meeting.pdf` — HTTP 404.

The 15 `gst_council_minute` documents use the reachable 37th–51st meeting minutes instead.

### EPF/EPFO statutory rules

The following 13 candidate EPFO PDFs were reachable but image-only scans with zero extractable text on 2026-12-19 (pages given in parentheses), so they were not ingested:

- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Coord_Notification_GSR604E_9107.pdf` (2 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Coord_Notification_GSR603E_9108-2.pdf` (3 pages)
- `https://pmvbry.epfindia.gov.in/wp-content/uploads/2025/09/EDLI_AmendmentEDLI_5662-2.pdf` (4 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/EDLI_AmendmentScheme_7736-11.pdf` (2 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Acturial_AmendmentPension_7737-2.pdf` (4 pages)
- `https://pmvbry.epfindia.gov.in/wp-content/uploads/2025/09/Pension_Notification_GSR440E_10062016.pdf` (16 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Pension_GazetteNotification_GSR387E_8314.pdf` (3 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Pension_GazetteNotification_GSR387E_11390.pdf` (3 pages)
- `https://pmvbry.epfindia.gov.in/wp-content/uploads/2025/09/Pension1_GSR132_11829.pdf` (3 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Pension_Amendment_EPS_12062015.pdf` (14 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/notification_schemes-7.pdf` (10 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Coord_18883-1.pdf` (3 pages)
- `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Ex_CompAudit_9676-10.pdf` (1 page)

All 20 `pf_rule` documents in the manifest were selected from text-bearing EPFO statutory PDFs (the EPF Act 1952 and Schemes, plus extractable amendment/notification gazette scans).

### EPFO circulars

During candidate harvesting, 95 additional EPFO circular PDFs from the official `pmvbry.epfindia.gov.in` / `pmvbry-cdn.epfindia.gov.in` uploads were reachable but yielded no extractable text (image-only scans; failure modes `EMPTY pages=1` through `EMPTY pages=59`, or `empty` in the later scan batches: 44 + 39 + 12 documents). Representative examples:

- `EMPTY pages=1` — 19/09/2025, Part payment of PF final settlements: `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/EPFOCircular_19092025_PartPaymentOfPFFinalSettlements.pdf`
- `EMPTY pages=2` — 01/12/2025, Discontinuation of Extension of Timeline for mandatory Aadhaar Seeding: `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/DiscontinuationOfAadhaarSeeding_31102025-1.pdf`
- `EMPTY pages=25` — 07/02/2024, SOP for handling Transaction-less and Inoperative Accounts: `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/SOP_for_transaction_less_inoperative_accounts.pdf`
- `EMPTY pages=59` — 06/12/2021, Enrollment of contractual/daily wage employees: `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Comp_Enroll_ContractEmployee_3259.pdf`
- `empty` — 18/05/2015, EDLI Exemption Proposal: `https://pmvbry.epfindia.gov.in/wp-content/uploads/2025/09/EDLI_ExemProposal_Clarifi_30000-8.pdf`

The 40 `epfo_circular` manifest rows use text-bearing circulars from the same official EPFO listings. Two candidate circulars were also replaced/excluded to avoid content overlap: EPFO index 13 duplicated the already-included `Code on Social Security 2023` statutory text, and EPFO index 59 (Launch of ECR instructions, `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/NDC_ECR-1.pdf`) carried legacy-encoding mojibake; the set was completed with clean, distinct EPFO circulars (including index 19, Rates of damages, 10/12/2024, `https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2025/09/Circular_Ratesofdamagesof-Unauthorisedaccommodation.pdf`).

## License table

| Source | License / copyright status | Applicable `public_domain_basis` |
|---|---|---|
| cbic.gov.in — GST notifications/circulars | Government of India official publication; no separate open licence | Indian Copyright Act 1957 s.52(1)(q) — government notification |
| cbic.gov.in — HSN table extract | Government of India work; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |
| gstcouncil.gov.in — GST Council minutes | Government minutes/public record; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |
| epfindia.gov.in — EPFO circulars | Government of India official publication; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |
| epfindia.gov.in / EPF Act 1952 rules — PF rules | Statutory rules / Government of India work; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |

Only the two exact `public_domain_basis` strings listed here are accepted by `scripts/validate_manifest.py`. Every manifest row must use one of them verbatim.

## HSN subset policy

The HSN table under `hsn/` is a **subset** of the CBIC HSN schedule, not the complete schedule. Selection criterion for Subprompt 2: include the HSN codes referenced by the 8 rate questions to be defined in Subprompt 6, plus neighbouring codes (same 4-digit heading/8-digit tariff family and adjacent chapter entries) needed to interpret those rates, up to the target of 25 rows. If the referenced set exceeds 25 rows, prioritize the directly referenced codes, record the overflow, and document the exact selection in the manifest/source notes. The subset boundary must be stated in the corpus README and never presented as the full CBIC schedule.
