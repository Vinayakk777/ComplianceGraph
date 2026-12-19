from __future__ import annotations

import pytest

from app.document_adapter import DocumentAdapter, DocumentAdapterError
from app.permissions import (
    PUBLIC_DOMAIN_BASES,
    PermissionGateError,
)


def row(**overrides: str) -> dict[str, str]:
    base = {
        "permission_status": "synthetic",
        "permission_ref": "",
        "source_url": "synthetic://lexg-001",
        "attribution_text": "Synthetic fixture.",
        "source_type": "synthetic",
        "synthetic_notice": "SYNTHETIC — NOT A REAL JUDGMENT",
    }
    base.update(overrides)
    return base


def public_domain_row(**overrides: str) -> dict[str, str]:
    base = {
        "permission_status": "public_domain",
        "license": "CC-BY-4.0",
        "public_domain_basis": "Indian Copyright Act 1957 s.52(1)(q) — court judgment",
        "source_url": "https://huggingface.co/datasets/example",
        "attribution_text": "Source: Example Court.",
        "source_type": "huggingface_dataset",
        "synthetic_notice": "",
    }
    base.update(overrides)
    return base


def test_accepts_synthetic() -> None:
    adapter = DocumentAdapter.from_row(row())
    assert adapter.status == "synthetic"
    assert adapter.is_synthetic()
    assert not adapter.is_cleared()
    assert not adapter.is_public_domain()
    record = adapter.to_record()
    assert record["permission_ref"] is None


def test_accepts_cleared_with_permission_reference() -> None:
    adapter = DocumentAdapter.from_row(
        row(
            permission_status="cleared",
            permission_ref="PERM-2026-001",
            source_url="https://example.invalid/judgment.pdf",
            attribution_text="Source: Example Court.",
            source_type="court_pdf",
            synthetic_notice="",
        )
    )
    assert adapter.status == "cleared"
    assert adapter.is_cleared()
    assert not adapter.is_synthetic()
    assert not adapter.is_public_domain()
    record = adapter.to_record()
    assert record["permission_ref"] == "PERM-2026-001"


@pytest.mark.parametrize("status", ["pending", "restricted", "unknown", ""])
def test_rejects_non_permitted_statuses(status: str) -> None:
    with pytest.raises(DocumentAdapterError):
        DocumentAdapter.from_row(row(permission_status=status))


def test_rejects_cleared_without_permission_reference() -> None:
    with pytest.raises(DocumentAdapterError, match="permission_ref"):
        DocumentAdapter.from_row(
            row(
                permission_status="cleared",
                permission_ref="",
                source_url="https://example.invalid/judgment.pdf",
                attribution_text="Source: Example Court.",
            )
        )


def test_rejects_cleared_without_source_url() -> None:
    with pytest.raises(DocumentAdapterError, match="source_url"):
        DocumentAdapter.from_row(
            row(
                permission_status="cleared",
                permission_ref="PERM-2026-001",
                source_url="",
                attribution_text="Source: Example Court.",
            )
        )


def test_rejects_cleared_without_attribution() -> None:
    with pytest.raises(DocumentAdapterError, match="attribution_text"):
        DocumentAdapter.from_row(
            row(
                permission_status="cleared",
                permission_ref="PERM-2026-001",
                source_url="https://example.invalid/judgment.pdf",
                attribution_text="",
            )
        )


def test_rejects_synthetic_without_synthetic_source_url() -> None:
    with pytest.raises(DocumentAdapterError, match="synthetic://"):
        DocumentAdapter.from_row(
            row(
                permission_status="synthetic",
                source_url="https://example.invalid/judgment.pdf",
            )
        )


def test_accepts_public_domain_with_valid_basis() -> None:
    adapter = DocumentAdapter.from_row(public_domain_row())
    assert adapter.status == "public_domain"
    assert adapter.is_public_domain()
    assert not adapter.is_synthetic()
    assert not adapter.is_cleared()
    record = adapter.to_record()
    assert record["license"] == "CC-BY-4.0"
    assert record["public_domain_basis"] == "Indian Copyright Act 1957 s.52(1)(q) — court judgment"
    assert record["permission_ref"] is None


@pytest.mark.parametrize("basis", sorted(PUBLIC_DOMAIN_BASES))
def test_accepts_all_valid_public_domain_bases(basis: str) -> None:
    adapter = DocumentAdapter.from_row(public_domain_row(public_domain_basis=basis))
    assert adapter.status == "public_domain"
    assert adapter.is_public_domain()
    record = adapter.to_record()
    assert record["public_domain_basis"] == basis


def test_rejects_public_domain_without_license() -> None:
    with pytest.raises(DocumentAdapterError, match="license"):
        DocumentAdapter.from_row(
            public_domain_row(license="")
        )


def test_rejects_public_domain_without_public_domain_basis() -> None:
    with pytest.raises(DocumentAdapterError, match="public_domain_basis"):
        DocumentAdapter.from_row(
            public_domain_row(public_domain_basis="")
        )


def test_rejects_public_domain_with_invalid_basis() -> None:
    with pytest.raises(DocumentAdapterError, match="not a recognized basis"):
        DocumentAdapter.from_row(
            public_domain_row(public_domain_basis="invalid basis")
        )


def test_document_adapter_error_is_permission_gate_error() -> None:
    assert issubclass(DocumentAdapterError, PermissionGateError)
