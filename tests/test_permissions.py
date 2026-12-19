from __future__ import annotations

import pytest

from app.permissions import (
    PUBLIC_DOMAIN_BASES,
    PermissionGateError,
    validate_permission_row,
)


def row(**overrides: str) -> dict[str, str]:
    base = {
        "permission_status": "synthetic",
        "permission_ref": "",
        "source_url": "synthetic://lexg-001",
        "attribution_text": "Synthetic fixture.",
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
    }
    base.update(overrides)
    return base


def test_accepts_synthetic() -> None:
    assert validate_permission_row(row()) == "synthetic"


def test_accepts_cleared_with_permission_reference() -> None:
    assert (
        validate_permission_row(
            row(
                permission_status="cleared",
                permission_ref="PERM-2026-001",
                source_url="https://example.invalid/judgment.pdf",
                attribution_text="Source: Example Court.",
            )
        )
        == "cleared"
    )


@pytest.mark.parametrize("status", ["pending", "restricted", "unknown", ""])
def test_rejects_non_permitted_statuses(status: str) -> None:
    with pytest.raises(PermissionGateError):
        validate_permission_row(row(permission_status=status))


def test_rejects_cleared_without_permission_reference() -> None:
    with pytest.raises(PermissionGateError, match="permission_ref"):
        validate_permission_row(
            row(
                permission_status="cleared",
                permission_ref="",
                source_url="https://example.invalid/judgment.pdf",
                attribution_text="Source: Example Court.",
            )
        )


def test_rejects_cleared_without_source_url() -> None:
    with pytest.raises(PermissionGateError, match="source_url"):
        validate_permission_row(
            row(
                permission_status="cleared",
                permission_ref="PERM-2026-001",
                source_url="",
                attribution_text="Source: Example Court.",
            )
        )


def test_rejects_cleared_without_attribution() -> None:
    with pytest.raises(PermissionGateError, match="attribution_text"):
        validate_permission_row(
            row(
                permission_status="cleared",
                permission_ref="PERM-2026-001",
                source_url="https://example.invalid/judgment.pdf",
                attribution_text="",
            )
        )


def test_accepts_public_domain_with_valid_basis() -> None:
    assert (
        validate_permission_row(public_domain_row())
        == "public_domain"
    )


@pytest.mark.parametrize("basis", sorted(PUBLIC_DOMAIN_BASES))
def test_accepts_all_valid_public_domain_bases(basis: str) -> None:
    assert (
        validate_permission_row(public_domain_row(public_domain_basis=basis))
        == "public_domain"
    )


def test_rejects_public_domain_without_license() -> None:
    with pytest.raises(PermissionGateError, match="license"):
        validate_permission_row(
            public_domain_row(license="")
        )


def test_rejects_public_domain_without_public_domain_basis() -> None:
    with pytest.raises(PermissionGateError, match="public_domain_basis"):
        validate_permission_row(
            public_domain_row(public_domain_basis="")
        )


def test_rejects_public_domain_with_invalid_basis() -> None:
    with pytest.raises(PermissionGateError, match="not a recognized basis"):
        validate_permission_row(
            public_domain_row(public_domain_basis="invalid basis")
        )
