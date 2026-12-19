# corpus/gst_pf/

corpus current as of 2025-12-31

The cutoff is defined once as `CORPUS_CUTOFF_DATE = "2025-12-31"` in `app/config.py` and enforced by `scripts/validate_manifest.py`. We chose 2025-12-31 (the last day of the prior calendar year, rather than a moving "today" date) so the snapshot is reproducible and every inclusion decision is tied to a fixed date.

## What this corpus is — and is not

`corpus/gst_pf/` is a small, curated, public-domain reference corpus of Indian Central GST and Employees' Provident Fund primary materials drawn only from official government sources: CBIC GST notifications, circulars and a structured HSN table extract, GST Council minutes, EPFO circulars, and EPF rules. It is not the full CBIC HSN schedule (the HSN table is a deliberately limited subset), not a complete corpus of GST or provident-fund law, and not a legal advice product; it contains no licensed databases, no Indian Kanoon material, and no third-party copyrighted works.

## Allowed `public_domain_basis` values

Only these two exact strings may appear in `manifest.csv`:

```
Indian Copyright Act 1957 s.52(1)(q) — government notification
Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work
```

## Allowed `category` values

Only these six exact values may appear in `manifest.csv`:

```
gst_notification
gst_circular
gst_council_minute
epfo_circular
hsn_table
pf_rule
```

## Sources and license mapping

| Source | Material | License / copyright status | Allowed `public_domain_basis` |
|---|---|---|---|
| cbic.gov.in | `gst_notification`, `gst_circular` | Government of India official publication; no separate open licence | Indian Copyright Act 1957 s.52(1)(q) — government notification |
| cbic.gov.in | `hsn_table` (structured extract) | Government of India work; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |
| gstcouncil.gov.in | `gst_council_minute` | Minutes/public record of the GST Council; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |
| epfindia.gov.in | `epfo_circular` | Government of India official publication; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |
| epfindia.gov.in / EPF Act 1952 rules | `pf_rule` | Statutory rules / Government of India work; no separate open licence | Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work |

## Manifest format

`manifest.csv` contains 180 rows for the fixed `2025-12-31` corpus: 40 `gst_notification`, 40 `gst_circular`, 15 `gst_council_minute`, 40 `epfo_circular`, 25 `hsn_table`, and 20 `pf_rule`. Raw text lives under `raw/<doc_id>.txt` (155 files) and structured HSN extracts under `hsn/<doc_id>.json` (25 files); `hsn_rates.json` contains 50 effective-dated entries for the 25 selected codes and is not the full CBIC schedule. See `SOURCING_PLAN.md` for sourcing notes and `reports/gst_pf_structure.md` for measured ingestion and GraphRAG counts.
