"""Tests-first contract for the deterministic GST/PF calculator.

Subprompt 4 is tests-only: ``app.tools.gst_calculator`` is intentionally not
implemented yet, so every test in this module fails at import time until
Subprompt 5 supplies the module.

PF formula decision: ``default`` (standard Indian payroll accounting)
------------------------------------------------------------------
``capped_wage = min(basic_wage + da, 15000)``

``employee_share = round_half_up(0.12 * capped_wage, 2)``
``employer_share = round_half_up(0.12 * capped_wage, 2)``
``eps_share      = round_half_up(0.0833 * capped_wage, 2)``
``epf_share      = round_half_up(0.1567 * capped_wage, 2)``
                  (employee 12% + employer EPF remainder ``0.12 - 0.0833``)
``total_pf       = round_half_up(0.24 * capped_wage, 2)``

Rounding rule
-------------
All monetary values use ``decimal.Decimal`` and ``ROUND_HALF_UP`` to two
decimal places: ``value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)``.
For example, ``Decimal("4.165")`` rounds to ``Decimal("4.17")`` under
``ROUND_HALF_UP``, whereas banker's rounding (``ROUND_HALF_EVEN``) gives
``Decimal("4.16")``.

Numeric type
------------
``Decimal`` is used consistently for rates, ceilings, thresholds, wages and
all PF outputs in these tests.

API contract exercised here
---------------------------
``lookup_gst_rate(hsn_code: str) -> dict``
    Success keys: ``{"rate", "effective_date", "source_doc_id"}``.
    Unknown/empty/malformed input: ``{"error": "hsn_not_found"}``.
    Returns the latest entry whose ``effective_date`` is on or before
    ``2025-12-31``. All 25 corpus HSN codes have two entries (2017-07-01 and
    2025-09-22), including all 8 codes exercised below.

``check_itc_eligibility(transaction_type: str) -> dict``
    Keys: ``{"eligible", "reason", "source_doc_id"}``.
    ``eligible`` is an exact ``bool``; unknown or empty transaction types
    return ``eligible=False`` with a non-empty reason and
    ``source_doc_id=None``.

``calculate_pf(basic_wage: Decimal, da: Decimal) -> dict``
    Keys: ``{"employee_share", "employer_share", "epf_share", "eps_share",
    "capped_wage", "total_pf"}``, all ``Decimal``. Negative ``basic_wage`` or
    ``da`` raises ``ValueError``.

``lookup_pf_ceiling() -> dict``
    Exact keys: ``{"ceiling", "effective_date", "source"}``; ``source`` is a
    ``doc_id`` present in ``corpus/gst_pf/manifest.csv``.

``lookup_gst_threshold(category: str) -> dict``
    Success keys: ``{"threshold", "effective_date", "source_doc_id"}``.
    Unknown/empty category: ``{"error": "threshold_not_found"}``.

Threshold source note
---------------------
``corpus/gst_pf/hsn_rates.json`` contains only HSN rate rows sourced from
``hsn_table`` manifest documents; it has no threshold table. The threshold
tests therefore use the corpus documents that state the values: GST Council
minute 38 (goods threshold Rs 40 lakh) and Notification 12/2017-Central Tax
(Rate) (services turnover threshold Rs 20 lakh).
"""

from __future__ import annotations

import csv
import importlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "corpus" / "gst_pf" / "manifest.csv"
CUTOFF_DATE = date(2025, 12, 31)


def _calculator():
    """Import lazily so every test fails on the missing module (tests-only)."""

    return importlib.import_module("app.tools.gst_calculator")


def _manifest_by_doc_id() -> dict[str, dict[str, str]]:
    with MANIFEST_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        return {row["doc_id"]: row for row in csv.DictReader(handle)}


def _assert_rate_result(
    result: dict,
    *,
    rate: str,
    effective_date: str,
    source_doc_id: str,
) -> None:
    assert isinstance(result, dict)
    assert set(result.keys()) == {"rate", "effective_date", "source_doc_id"}
    assert isinstance(result["rate"], Decimal)
    assert result == {
        "rate": Decimal(rate),
        "effective_date": effective_date,
        "source_doc_id": source_doc_id,
    }


def _assert_pf_result(
    result: dict,
    *,
    capped_wage: str,
    employee_share: str,
    employer_share: str,
    eps_share: str,
    epf_share: str,
    total_pf: str,
) -> None:
    expected_keys = {
        "employee_share",
        "employer_share",
        "epf_share",
        "eps_share",
        "capped_wage",
        "total_pf",
    }
    assert isinstance(result, dict)
    assert set(result.keys()) == expected_keys
    for key in expected_keys:
        assert isinstance(result[key], Decimal), f"{key} must be Decimal"
    assert result == {
        "employee_share": Decimal(employee_share),
        "employer_share": Decimal(employer_share),
        "epf_share": Decimal(epf_share),
        "eps_share": Decimal(eps_share),
        "capped_wage": Decimal(capped_wage),
        "total_pf": Decimal(total_pf),
    }


class TestLookupGstRate:
    def test_0402_returns_latest_2025_rate_and_date(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 0402:
        #   2017-07-01 rate 5, 2025-09-22 rate 5; both <= 2025-12-31.
        # Latest effective date is 2025-09-22, source doc hsn-0402.
        result = calc.lookup_gst_rate("0402")
        _assert_rate_result(
            result,
            rate="5",
            effective_date="2025-09-22",
            source_doc_id="hsn-0402",
        )

    def test_1006_returns_latest_2025_rate_and_date(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 1006:
        #   2017-07-01 rate 5, 2025-09-22 rate 5; latest <= cutoff is
        #   2025-09-22, source doc hsn-1006.
        result = calc.lookup_gst_rate("1006")
        _assert_rate_result(
            result,
            rate="5",
            effective_date="2025-09-22",
            source_doc_id="hsn-1006",
        )

    def test_1905_returns_latest_2025_reduced_rate(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 1905:
        #   2017-07-01 rate 18, 2025-09-22 rate 5; latest <= cutoff is the
        #   2025-09-22 entry, not the 2017 entry, source hsn-1905.
        result = calc.lookup_gst_rate("1905")
        _assert_rate_result(
            result,
            rate="5",
            effective_date="2025-09-22",
            source_doc_id="hsn-1905",
        )

    def test_2202_returns_latest_2025_increased_rate(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 2202:
        #   2017-07-01 rate 28, 2025-09-22 rate 40; latest <= cutoff is
        #   2025-09-22 at 40, source hsn-2202.
        result = calc.lookup_gst_rate("2202")
        _assert_rate_result(
            result,
            rate="40",
            effective_date="2025-09-22",
            source_doc_id="hsn-2202",
        )

    def test_3004_returns_latest_2025_reduced_rate(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 3004:
        #   2017-07-01 rate 12, 2025-09-22 rate 5; latest <= cutoff is
        #   2025-09-22 at 5, source hsn-3004.
        result = calc.lookup_gst_rate("3004")
        _assert_rate_result(
            result,
            rate="5",
            effective_date="2025-09-22",
            source_doc_id="hsn-3004",
        )

    def test_3926_returns_latest_2025_reduced_rate(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 3926:
        #   2017-07-01 rate 28, 2025-09-22 rate 18; latest <= cutoff is
        #   2025-09-22 at 18, source hsn-3926.
        result = calc.lookup_gst_rate("3926")
        _assert_rate_result(
            result,
            rate="18",
            effective_date="2025-09-22",
            source_doc_id="hsn-3926",
        )

    def test_8703_returns_latest_2025_reduced_rate(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 8703:
        #   2017-07-01 rate 28, 2025-09-22 rate 18; latest <= cutoff is
        #   2025-09-22 at 18, source hsn-8703.
        result = calc.lookup_gst_rate("8703")
        _assert_rate_result(
            result,
            rate="18",
            effective_date="2025-09-22",
            source_doc_id="hsn-8703",
        )

    def test_9503_returns_latest_2025_reduced_rate(self) -> None:
        calc = _calculator()
        # hsn_rates.json rows for 9503:
        #   2017-07-01 rate 12, 2025-09-22 rate 5; latest <= cutoff is
        #   2025-09-22 at 5, source hsn-9503.
        result = calc.lookup_gst_rate("9503")
        _assert_rate_result(
            result,
            rate="5",
            effective_date="2025-09-22",
            source_doc_id="hsn-9503",
        )

    def test_unknown_code_returns_error_without_rate(self) -> None:
        calc = _calculator()
        result = calc.lookup_gst_rate("9999")
        assert result == {"error": "hsn_not_found"}
        assert "rate" not in result

    def test_empty_code_returns_error(self) -> None:
        calc = _calculator()
        result = calc.lookup_gst_rate("")
        assert result == {"error": "hsn_not_found"}

    def test_malformed_code_returns_error(self) -> None:
        calc = _calculator()
        # Exact-digits API: a prefixed/non-digit value is malformed, not a
        # fuzzy lookup.
        result = calc.lookup_gst_rate("HSN-1006")
        assert result == {"error": "hsn_not_found"}


class TestCheckItcEligibility:
    def test_blocked_motor_vehicle_personal_use_is_ineligible(self) -> None:
        calc = _calculator()
        # CGST s.17(5) blocked-credit example: motor vehicle for personal use.
        result = calc.check_itc_eligibility("motor_vehicle_personal_use")
        assert result["eligible"] is False
        assert isinstance(result["eligible"], bool)

    def test_blocked_credit_has_exact_keys_and_nonempty_reason(self) -> None:
        calc = _calculator()
        result = calc.check_itc_eligibility("motor_vehicle_personal_use")
        assert set(result.keys()) == {"eligible", "reason", "source_doc_id"}
        assert isinstance(result["reason"], str)
        assert result["reason"].strip()

    def test_blocked_credit_cites_corpus_circular(self) -> None:
        calc = _calculator()
        result = calc.check_itc_eligibility("motor_vehicle_personal_use")
        # Circular 231/25/2024-GST (demo/motor vehicles) is manifest row
        # gst-circ-1003230 and discusses s.17(5) motor vehicle credit.
        assert result["source_doc_id"] == "gst-circ-1003230"

    def test_eligible_raw_material_business_purchase_is_eligible(self) -> None:
        calc = _calculator()
        # Eligible transaction: raw material purchase for business use.
        result = calc.check_itc_eligibility("raw_material_business")
        assert result["eligible"] is True
        assert isinstance(result["eligible"], bool)

    def test_eligible_transaction_has_exact_keys_and_nonempty_reason(self) -> None:
        calc = _calculator()
        result = calc.check_itc_eligibility("raw_material_business")
        assert set(result.keys()) == {"eligible", "reason", "source_doc_id"}
        assert isinstance(result["reason"], str)
        assert result["reason"].strip()

    def test_eligible_transaction_cites_corpus_circular(self) -> None:
        calc = _calculator()
        result = calc.check_itc_eligibility("raw_material_business")
        # Circular 241/35/2024-GST (s.16(2)(b) ITC on goods supplied under
        # Ex-Works contract) is manifest row gst-circ-1003255.
        assert result["source_doc_id"] == "gst-circ-1003255"

    def test_unknown_transaction_type_is_not_eligible_and_has_no_source(self) -> None:
        calc = _calculator()
        result = calc.check_itc_eligibility("unknown_transaction_type")
        assert set(result.keys()) == {"eligible", "reason", "source_doc_id"}
        assert result["eligible"] is False
        assert isinstance(result["reason"], str)
        assert result["reason"].strip()
        assert "unknown" in result["reason"].lower()
        assert result["source_doc_id"] is None

    def test_empty_transaction_type_is_not_eligible_and_has_no_source(self) -> None:
        calc = _calculator()
        result = calc.check_itc_eligibility("")
        assert set(result.keys()) == {"eligible", "reason", "source_doc_id"}
        assert result["eligible"] is False
        assert isinstance(result["reason"], str)
        assert result["reason"].strip()
        assert result["source_doc_id"] is None


class TestCalculatePf:
    def test_zero_wages(self) -> None:
        calc = _calculator()
        # capped_wage = min(0 + 0, 15000) = 0
        # employee = 0 * 0.12 = 0.00
        # employer = 0 * 0.12 = 0.00
        # eps = 0 * 0.0833 = 0.00
        # epf = 0 * 0.1567 = 0.00
        # total = 0 * 0.24 = 0.00
        result = calc.calculate_pf(Decimal("0"), Decimal("0"))
        _assert_pf_result(
            result,
            capped_wage="0.00",
            employee_share="0.00",
            employer_share="0.00",
            eps_share="0.00",
            epf_share="0.00",
            total_pf="0.00",
        )

    def test_basic_10000_da_0_uncapped(self) -> None:
        calc = _calculator()
        # capped_wage = min(10000 + 0, 15000) = 10000
        # employee = 10000 * 0.12 = 1200.00
        # employer = 10000 * 0.12 = 1200.00
        # eps = 10000 * 0.0833 = 833.00
        # epf = 10000 * 0.1567 = 1567.00 (= 1200 + (1200 - 833))
        # total = 10000 * 0.24 = 2400.00
        result = calc.calculate_pf(Decimal("10000"), Decimal("0"))
        _assert_pf_result(
            result,
            capped_wage="10000.00",
            employee_share="1200.00",
            employer_share="1200.00",
            eps_share="833.00",
            epf_share="1567.00",
            total_pf="2400.00",
        )

    def test_basic_15000_da_0_at_cap(self) -> None:
        calc = _calculator()
        # capped_wage = min(15000 + 0, 15000) = 15000
        # employee = 15000 * 0.12 = 1800.00
        # employer = 15000 * 0.12 = 1800.00
        # eps = 15000 * 0.0833 = 1249.50
        # epf = 15000 * 0.1567 = 2350.50
        # total = 15000 * 0.24 = 3600.00
        result = calc.calculate_pf(Decimal("15000"), Decimal("0"))
        _assert_pf_result(
            result,
            capped_wage="15000.00",
            employee_share="1800.00",
            employer_share="1800.00",
            eps_share="1249.50",
            epf_share="2350.50",
            total_pf="3600.00",
        )

    def test_basic_20000_da_0_capped_at_15000(self) -> None:
        calc = _calculator()
        # capped_wage = min(20000 + 0, 15000) = 15000
        # employee = 15000 * 0.12 = 1800.00
        # employer = 15000 * 0.12 = 1800.00
        # eps = 15000 * 0.0833 = 1249.50
        # epf = 15000 * 0.1567 = 2350.50
        # total = 15000 * 0.24 = 3600.00
        result = calc.calculate_pf(Decimal("20000"), Decimal("0"))
        _assert_pf_result(
            result,
            capped_wage="15000.00",
            employee_share="1800.00",
            employer_share="1800.00",
            eps_share="1249.50",
            epf_share="2350.50",
            total_pf="3600.00",
        )

    def test_basic_10000_da_5000_reaches_cap(self) -> None:
        calc = _calculator()
        # capped_wage = min(10000 + 5000, 15000) = min(15000, 15000) = 15000
        # employee = 15000 * 0.12 = 1800.00
        # employer = 15000 * 0.12 = 1800.00
        # eps = 15000 * 0.0833 = 1249.50
        # epf = 15000 * 0.1567 = 2350.50
        # total = 15000 * 0.24 = 3600.00
        result = calc.calculate_pf(Decimal("10000"), Decimal("5000"))
        _assert_pf_result(
            result,
            capped_wage="15000.00",
            employee_share="1800.00",
            employer_share="1800.00",
            eps_share="1249.50",
            epf_share="2350.50",
            total_pf="3600.00",
        )

    def test_basic_20000_da_5000_capped_at_15000(self) -> None:
        calc = _calculator()
        # capped_wage = min(20000 + 5000, 15000) = 15000
        # employee = 15000 * 0.12 = 1800.00
        # employer = 15000 * 0.12 = 1800.00
        # eps = 15000 * 0.0833 = 1249.50
        # epf = 15000 * 0.1567 = 2350.50
        # total = 15000 * 0.24 = 3600.00
        result = calc.calculate_pf(Decimal("20000"), Decimal("5000"))
        _assert_pf_result(
            result,
            capped_wage="15000.00",
            employee_share="1800.00",
            employer_share="1800.00",
            eps_share="1249.50",
            epf_share="2350.50",
            total_pf="3600.00",
        )

    def test_round_half_up_not_bankers_rounding_at_half_cent(self) -> None:
        calc = _calculator()
        # capped_wage = min(50 + 0, 15000) = 50
        # employee = 50 * 0.12 = 6.00
        # employer = 50 * 0.12 = 6.00
        # eps = 50 * 0.0833 = 4.165 -> ROUND_HALF_UP = 4.17
        #   (ROUND_HALF_EVEN on exact Decimal("4.165") would give 4.16)
        # epf = 50 * 0.1567 = 7.835 -> ROUND_HALF_UP = 7.84
        # total = 50 * 0.24 = 12.00
        result = calc.calculate_pf(Decimal("50"), Decimal("0"))
        _assert_pf_result(
            result,
            capped_wage="50.00",
            employee_share="6.00",
            employer_share="6.00",
            eps_share="4.17",
            epf_share="7.84",
            total_pf="12.00",
        )

    def test_negative_basic_wage_raises_value_error(self) -> None:
        calc = _calculator()
        with pytest.raises(ValueError):
            calc.calculate_pf(Decimal("-1"), Decimal("0"))

    def test_negative_da_raises_value_error(self) -> None:
        calc = _calculator()
        with pytest.raises(ValueError):
            calc.calculate_pf(Decimal("100"), Decimal("-0.01"))


class TestLookupPfCeiling:
    def test_pf_ceiling_has_exact_keys(self) -> None:
        calc = _calculator()
        result = calc.lookup_pf_ceiling()
        assert set(result.keys()) == {"ceiling", "effective_date", "source"}

    def test_pf_ceiling_is_15000_decimal(self) -> None:
        calc = _calculator()
        result = calc.lookup_pf_ceiling()
        assert isinstance(result["ceiling"], Decimal)
        assert result["ceiling"] == Decimal("15000")

    def test_pf_ceiling_effective_date_is_nonempty_iso_date(self) -> None:
        calc = _calculator()
        result = calc.lookup_pf_ceiling()
        assert isinstance(result["effective_date"], str)
        assert result["effective_date"].strip()
        assert date.fromisoformat(result["effective_date"]) <= CUTOFF_DATE

    def test_pf_ceiling_source_is_nonempty_string(self) -> None:
        calc = _calculator()
        result = calc.lookup_pf_ceiling()
        assert isinstance(result["source"], str)
        assert result["source"].strip()

    def test_pf_ceiling_result_is_deterministic(self) -> None:
        calc = _calculator()
        assert calc.lookup_pf_ceiling() == calc.lookup_pf_ceiling()


class TestLookupGstThreshold:
    def test_goods_threshold_is_40_lakh(self) -> None:
        calc = _calculator()
        # Rs 40 lakh = 40 * 100000 = 4,000,000.
        # gstcouncil-minute-38 records: "Threshold increased to Rs 40 lakh in
        # goods" (manifest category gst_council_minute).
        result = calc.lookup_gst_threshold("goods")
        assert set(result.keys()) == {"threshold", "effective_date", "source_doc_id"}
        assert isinstance(result["threshold"], Decimal)
        assert result == {
            "threshold": Decimal("4000000"),
            "effective_date": "2019-04-01",
            "source_doc_id": "gstcouncil-minute-38",
        }

    def test_services_threshold_is_20_lakh(self) -> None:
        calc = _calculator()
        # Rs 20 lakh = 20 * 100000 = 2,000,000.
        # gst-notif-1000996 (Notification 12/2017-Central Tax (Rate)) records
        # aggregate turnover "up to twenty lakh rupees" for services; GST
        # commenced 2017-07-01.
        result = calc.lookup_gst_threshold("services")
        assert set(result.keys()) == {"threshold", "effective_date", "source_doc_id"}
        assert isinstance(result["threshold"], Decimal)
        assert result == {
            "threshold": Decimal("2000000"),
            "effective_date": "2017-07-01",
            "source_doc_id": "gst-notif-1000996",
        }

    def test_success_keys_are_exact(self) -> None:
        calc = _calculator()
        result = calc.lookup_gst_threshold("goods")
        assert set(result.keys()) == {"threshold", "effective_date", "source_doc_id"}
        assert "error" not in result

    def test_threshold_effective_dates_are_iso_dates_within_cutoff(self) -> None:
        calc = _calculator()
        for category in ("goods", "services"):
            result = calc.lookup_gst_threshold(category)
            assert isinstance(result["effective_date"], str)
            assert date.fromisoformat(result["effective_date"]) <= CUTOFF_DATE

    def test_unknown_category_returns_error(self) -> None:
        calc = _calculator()
        result = calc.lookup_gst_threshold("unknown_category")
        assert result == {"error": "threshold_not_found"}

    def test_empty_category_returns_error(self) -> None:
        calc = _calculator()
        result = calc.lookup_gst_threshold("")
        assert result == {"error": "threshold_not_found"}


class TestSourceProvenance:
    def test_every_returned_source_doc_id_exists_in_manifest(self) -> None:
        calc = _calculator()
        manifest = _manifest_by_doc_id()
        source_ids: set[str] = set()

        for code in (
            "0402",
            "1006",
            "1905",
            "2202",
            "3004",
            "3926",
            "8703",
            "9503",
        ):
            rate_result = calc.lookup_gst_rate(code)
            assert "source_doc_id" in rate_result
            source_ids.add(rate_result["source_doc_id"])

        for transaction_type in ("motor_vehicle_personal_use", "raw_material_business"):
            itc_result = calc.check_itc_eligibility(transaction_type)
            assert "source_doc_id" in itc_result
            source_ids.add(itc_result["source_doc_id"])

        ceiling_result = calc.lookup_pf_ceiling()
        assert "source" in ceiling_result
        source_ids.add(ceiling_result["source"])

        for category in ("goods", "services"):
            threshold_result = calc.lookup_gst_threshold(category)
            assert "source_doc_id" in threshold_result
            source_ids.add(threshold_result["source_doc_id"])

        assert source_ids
        missing = sorted(doc_id for doc_id in source_ids if doc_id not in manifest)
        assert missing == []

    def test_hsn_rate_source_doc_ids_are_hsn_table_manifest_rows(self) -> None:
        calc = _calculator()
        manifest = _manifest_by_doc_id()
        for code in (
            "0402",
            "1006",
            "1905",
            "2202",
            "3004",
            "3926",
            "8703",
            "9503",
        ):
            result = calc.lookup_gst_rate(code)
            doc_id = result["source_doc_id"]
            assert doc_id in manifest
            assert manifest[doc_id]["category"] == "hsn_table"

    def test_gst_threshold_sources_match_documented_corpus_categories(self) -> None:
        calc = _calculator()
        manifest = _manifest_by_doc_id()
        # hsn_rates.json has no threshold rows; these GST thresholds come from
        # the corpus documents that state them, not from hsn_table rows.
        expected = {
            "goods": ("gstcouncil-minute-38", "gst_council_minute"),
            "services": ("gst-notif-1000996", "gst_notification"),
        }
        for category, (expected_doc_id, expected_category) in expected.items():
            result = calc.lookup_gst_threshold(category)
            doc_id = result["source_doc_id"]
            assert doc_id == expected_doc_id
            assert doc_id in manifest
            assert manifest[doc_id]["category"] == expected_category

    def test_itc_source_doc_ids_are_circular_manifest_rows(self) -> None:
        calc = _calculator()
        manifest = _manifest_by_doc_id()
        expected = {
            "motor_vehicle_personal_use": "gst-circ-1003230",
            "raw_material_business": "gst-circ-1003255",
        }
        for transaction_type, expected_doc_id in expected.items():
            result = calc.check_itc_eligibility(transaction_type)
            doc_id = result["source_doc_id"]
            assert doc_id == expected_doc_id
            assert doc_id in manifest
            assert manifest[doc_id]["category"] == "gst_circular"

    def test_pf_ceiling_source_is_a_manifest_document(self) -> None:
        calc = _calculator()
        manifest = _manifest_by_doc_id()
        result = calc.lookup_pf_ceiling()
        assert result["source"] in manifest
