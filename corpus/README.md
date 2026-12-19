# LexGraph Synthetic Corpus

This directory contains **engineering fixtures only**. Every document is
fictional and begins with:

```text
SYNTHETIC — NOT A REAL JUDGMENT
```

The fixtures use a fictional court, fictional people, fictional cases,
fictional citations, and a fictional statute. They are not legal authority and
must not be cited.

## Contents

- `manifest.csv` — one row per fixture.
- `retrieval-questions.csv` — fifteen test questions with expected document IDs
  and phrases.
- `synthetic/lexg-001.txt` … `lexg-008.txt` — the eight fixtures.

## Verify

From the repository root:

```powershell
python scripts/validate_phase0.py
```

The validator checks:

- the manifest has eight unique rows;
- every fixture exists;
- every fixture begins with the synthetic label;
- every checksum matches;
- every question points to an existing document;
- every expected phrase appears in that document;
- no document is marked `pending` or `restricted`.

## Future real documents

Do not add real judgments here. A future real corpus must:

1. Have a written permission record.
2. Use `permission_status = cleared` and a non-empty `permission_ref`.
3. Record the official or licensed `source_url` and required attribution.
4. Pass the ingestion gate, which rejects `pending` and `restricted` rows.

The manifest format is documented in `docs/manifest-format.md`.
