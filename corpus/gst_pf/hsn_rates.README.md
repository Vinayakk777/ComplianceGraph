# `hsn_rates.json` — selected HSN GST rate history

`hsn_rates.json` is a machine-readable array of GST rates for the **25 selected HSN codes** covered by the structured extracts in `hsn/`. It is a companion to those per-code JSON documents (`hsn/<doc_id>.json`) and is deliberately **not** a reproduction of the full CBIC HSN/rate schedule.

## Subset policy

- The selection is limited to the HSN codes referenced by the **8 future Subprompt 6 rate questions**, plus their immediate same-chapter neighbours needed to interpret those rates and classification boundaries. The eight questions are not authored until Subprompt 6, so the selection was fixed now from the planned rate-question set and kept to **25 codes** (the target range was 25–40 codes).
- Selected codes (grouped by chapter): `0402`, `0403`, `0405` (ch. 04); `0801` (08); `0902` (09); `1006` (10); `1701` (17); `1905` (19); `2106` (21); `2202` (22); `2402` (24); `2710` (27); `3004` (30); `3926` (39); `6403` (64); `7108` (71); `7308` (73); `8413`, `8471` (84); `8504`, `8517`, `8528` (85); `8703` (87); `9403` (94); `9503` (95).
- Each code has one structured extract row per source schedule in `hsn/hsn-<code>.json`, together with the source notification metadata and URLs. Those 25 extracts are the 25 `hsn_table` rows in `manifest.csv` and are the only `source_doc_id` values referenced by this file.
- This file is a curated subset and must never be presented as the complete CBIC HSN schedule.

## Record schema

Each array element has exactly these fields:

| field | meaning |
|---|---|
| `hsn_code` | The selected HSN code (e.g. `"0405"`). |
| `description` | The description of the exact schedule entry for that code at that effective date (2017 and 2025 descriptions can differ). |
| `gst_rate` | Combined GST rate in percent (the CBIC rate notifications state the CGST component; `gst_rate = 2 × CGST rate`, e.g. 2.5% CGST + 2.5% SGST/UTGST = 5%). |
| `effective_date` | ISO date (`YYYY-MM-DD`) from which the entry's rate applies. |
| `source_doc_id` | A `doc_id` in `manifest.csv` whose `category` is `hsn_table`; the matching structured file is `hsn/<source_doc_id>.json`. |

There is **one entry per `(hsn_code, effective_date)`**. When a rate or entry description changes, a new dated entry is added rather than overwriting the earlier one.

## Sources and cutoff

- `2017-07-01`: Notification No. `1/2017-Central Tax (Rate)` dated 2017-06-28 (`manifest` doc `gst-notif-1001010`; source page `https://taxinformation.cbic.gov.in/content-page/explore-notification/1001010`).
- `2025-09-22`: Notification No. `09/2025-Central Tax (Rate)` dated 2025-09-17 (`manifest` doc `gst-notif-1010436`; source page `https://taxinformation.cbic.gov.in/content-page/explore-notification/1010436`), which supersedes `1/2017-Central Tax (Rate)`.
- There are therefore 25 codes × 2 effective dates = **50 rate entries**. The later `19/2025-Central Tax (Rate)` change for tobacco heading `2402` takes effect on 2026-02-01, after `CORPUS_CUTOFF_DATE = "2025-12-31"`, so it is excluded.
- All included dates are on or before `CORPUS_CUTOFF_DATE = "2025-12-31"` (defined in `app/config.py`).

## Effective-dating rule (calculator contract)

When looking up a rate for an HSN code and an as-of date:

1. Clamp the query date to the corpus cutoff: `query_date = min(as_of_date, CORPUS_CUTOFF_DATE)`.
2. Filter entries for the requested `hsn_code` to those with `effective_date <= query_date`.
3. Choose the entry with the **latest `effective_date`** among them. Do not use an entry whose `effective_date` is after the query date or after `CORPUS_CUTOFF_DATE`.
4. If no entry has `effective_date <= query_date`, return no rate rather than falling back to a future rate.

At the corpus cutoff (2025-12-31), the latest applicable `effective_date` for every selected code is `2025-09-22`.
