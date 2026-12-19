"""Deterministic GST/PF calculator.

Pure Python only: no database, no LLM, no network, and no randomness. The only
import-time data read is ``corpus/gst_pf/hsn_rates.json``; ITC, PF-ceiling and
GST-threshold tables are small inline constants with provenance doc IDs that
all exist in ``corpus/gst_pf/manifest.csv``.

PF formula (``capped_wage = C = min(basic_wage + da, 15000)``)
-------------------------------------------------------------
``employee_share = round_half_up(0.12 * C, 2)``
``employer_share = round_half_up(0.12 * C, 2)``
``eps_share      = round_half_up(0.0833 * C, 2)``
``epf_share      = round_half_up(0.12 * C + (0.12 * C - 0.0833 * C), 2)``
``total_pf       = round_half_up(employee_share + employer_share, 2)``

Every monetary value is a ``decimal.Decimal`` quantized to two decimal places
with ``ROUND_HALF_UP`` (for example ``Decimal("4.165") -> Decimal("4.17")``,
not banker's rounding ``4.16``). Before independent field rounding:

    epf_share + eps_share == (0.12 + 0.0833) * C == 0.24 * C == total_pf

After each field is independently quantized to two decimals, half-cent cases
can differ by one paisa (e.g. ``C = 50`` gives ``eps_share = 4.17``,
``epf_share = 7.84``, ``total_pf = 12.00``). This matches the documented
formula and rounding contract.

Rates, ceilings and thresholds are wrapped as ``Decimal`` values. Negative PF
inputs raise ``ValueError``.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from app.config import CORPUS_CUTOFF_DATE

_CORPUS_DIR = Path(__file__).resolve().parents[2] / "corpus" / "gst_pf"
_HSN_RATES_PATH = _CORPUS_DIR / "hsn_rates.json"
_TWO_PLACES = Decimal("0.01")
_PF_WAGE_CEILING = Decimal("15000")
_CUTOFF_DATE = date.fromisoformat(CORPUS_CUTOFF_DATE)


def _normalize_key(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _load_hsn_rates() -> dict[str, list[dict[str, object]]]:
    with _HSN_RATES_PATH.open("r", encoding="utf-8") as handle:
        rows = json.load(handle)
    index: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        index.setdefault(str(row["hsn_code"]), []).append(row)
    for entries in index.values():
        entries.sort(key=lambda entry: str(entry["effective_date"]))
    return index


_HSN_RATES_BY_CODE = _load_hsn_rates()


# CGST Act s.17(5) blocked credit and s.16(2)(b) eligible credit, sourced from
# manifest rows gst-circ-1003230 and gst-circ-1003255 respectively.
_ITC_RULES: dict[str, dict[str, object]] = {
    "motor_vehicle_personal_use": {
        "eligible": False,
        "reason": (
            "Input tax credit is blocked under CGST Act s.17(5)(a) for motor "
            "vehicles used for personal purposes; Circular 231/25/2024-GST "
            "clarifies the restriction on ITC in respect of demo vehicles."
        ),
        "source_doc_id": "gst-circ-1003230",
    },
    "raw_material_business": {
        "eligible": True,
        "reason": (
            "Input tax credit is available on raw materials purchased for "
            "business use under CGST Act s.16(2)(b); Circular 241/35/2024-GST "
            "clarifies ITC on goods delivered at the supplier's place under an "
            "Ex-Works contract."
        ),
        "source_doc_id": "gst-circ-1003255",
    },
}

# GST turnover thresholds stated in the cited manifest documents:
# - gstcouncil-minute-38: "Threshold increased to Rs 40 lakh in goods"
# - gst-notif-1000996: aggregate turnover up to twenty lakh rupees for services;
#   the notification comes into force on 1 July 2017.
_GST_THRESHOLDS: dict[str, dict[str, object]] = {
    "goods": {
        "threshold": Decimal("4000000"),
        "effective_date": "2019-04-01",
        "source_doc_id": "gstcouncil-minute-38",
    },
    "services": {
        "threshold": Decimal("2000000"),
        "effective_date": "2017-07-01",
        "source_doc_id": "gst-notif-1000996",
    },
}

# The Employees' Provident Funds Scheme, 1952 caps contributions on monthly
# pay of fifteen thousand rupees (manifest date 1952-11-02).
_PF_CEILING_RESULT = {
    "ceiling": _PF_WAGE_CEILING,
    "effective_date": "1952-11-02",
    "source": "pf-rule-epf-scheme-1952",
}


def lookup_gst_rate(hsn_code: str) -> dict:
    """Return the latest GST rate on or before the corpus cutoff for an HSN code.

    Input is stripped; only exact digit strings are accepted. Unknown, empty,
    or malformed input returns ``{"error": "hsn_not_found"}``.
    """

    if not isinstance(hsn_code, str):
        return {"error": "hsn_not_found"}
    code = hsn_code.strip()
    if not code or not code.isdigit():
        return {"error": "hsn_not_found"}

    entries = _HSN_RATES_BY_CODE.get(code)
    if not entries:
        return {"error": "hsn_not_found"}

    applicable = [
        entry
        for entry in entries
        if date.fromisoformat(str(entry["effective_date"])) <= _CUTOFF_DATE
    ]
    if not applicable:
        return {"error": "hsn_not_found"}

    latest = max(applicable, key=lambda entry: str(entry["effective_date"]))
    return {
        "rate": Decimal(str(latest["gst_rate"])),
        "effective_date": str(latest["effective_date"]),
        "source_doc_id": str(latest["source_doc_id"]),
    }


def check_itc_eligibility(transaction_type: str) -> dict:
    """Return ITC eligibility for a canonical transaction type.

    Matching is case-insensitive and whitespace-normalized. Unknown or empty
    transaction types return ineligible with a reason and ``source_doc_id`` of
    ``None``.
    """

    if not isinstance(transaction_type, str):
        key = ""
    else:
        key = _normalize_key(transaction_type)
    rule = _ITC_RULES.get(key)
    if rule is None:
        return {
            "eligible": False,
            "reason": "Unknown transaction type: no ITC rule available.",
            "source_doc_id": None,
        }
    return {
        "eligible": bool(rule["eligible"]),
        "reason": str(rule["reason"]),
        "source_doc_id": rule["source_doc_id"],
    }


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def calculate_pf(basic_wage: Decimal, da: Decimal = Decimal("0")) -> dict:
    """Calculate monthly PF contributions using ``ROUND_HALF_UP`` to 2dp."""

    basic = _to_decimal(basic_wage)
    dearness = _to_decimal(da)
    if basic < 0 or dearness < 0:
        raise ValueError("basic_wage and da must be non-negative")

    wage = basic + dearness
    capped_wage = min(wage, _PF_WAGE_CEILING).quantize(
        _TWO_PLACES, rounding=ROUND_HALF_UP
    )

    employee_share = (Decimal("0.12") * capped_wage).quantize(
        _TWO_PLACES, rounding=ROUND_HALF_UP
    )
    employer_share = (Decimal("0.12") * capped_wage).quantize(
        _TWO_PLACES, rounding=ROUND_HALF_UP
    )
    eps_share = (Decimal("0.0833") * capped_wage).quantize(
        _TWO_PLACES, rounding=ROUND_HALF_UP
    )
    epf_share = (
        Decimal("0.12") * capped_wage
        + (Decimal("0.12") * capped_wage - Decimal("0.0833") * capped_wage)
    ).quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
    total_pf = (employee_share + employer_share).quantize(
        _TWO_PLACES, rounding=ROUND_HALF_UP
    )

    return {
        "employee_share": employee_share,
        "employer_share": employer_share,
        "epf_share": epf_share,
        "eps_share": eps_share,
        "capped_wage": capped_wage,
        "total_pf": total_pf,
    }


def lookup_pf_ceiling() -> dict:
    """Return the statutory PF wage ceiling and its corpus source."""

    return dict(_PF_CEILING_RESULT)


def lookup_gst_threshold(category: str) -> dict:
    """Return the GST turnover threshold for a category (goods or services)."""

    if not isinstance(category, str):
        return {"error": "threshold_not_found"}
    key = _normalize_key(category)
    entry = _GST_THRESHOLDS.get(key)
    if entry is None:
        return {"error": "threshold_not_found"}
    return {
        "threshold": entry["threshold"],
        "effective_date": entry["effective_date"],
        "source_doc_id": entry["source_doc_id"],
    }
