from __future__ import annotations

from collections.abc import Mapping


class PermissionGateError(ValueError):
    """Raised when a manifest row is not permitted for ingestion."""


PUBLIC_DOMAIN_BASES = {
    "Indian Copyright Act 1957 s.52(1)(q) — court judgment",
    "Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — Government work (bare act)",
    "CC-BY-4.0 dataset compilation — underlying text is Government work",
    "Indian Copyright Act 1957 s.52(1)(q) — government notification",
    "Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — government work",
}


def validate_permission_row(row: Mapping[str, str]) -> str:
    """Validate the permission status of a manifest row.

    Accepts synthetic, cleared (with permission_ref, source_url, attribution_text),
    and public_domain (with license and public_domain_basis).
    Pending, restricted, and unknown statuses are rejected before any database write.
    """

    status = (row.get("permission_status") or "").strip().lower()
    permission_ref = (row.get("permission_ref") or "").strip()
    source_url = (row.get("source_url") or "").strip()
    attribution = (row.get("attribution_text") or "").strip()
    license_val = (row.get("license") or "").strip()
    public_domain_basis = (row.get("public_domain_basis") or "").strip()

    if status == "synthetic":
        return status

    if status == "cleared":
        if not permission_ref:
            raise PermissionGateError(
                "cleared document is missing a non-empty permission_ref"
            )
        if not source_url:
            raise PermissionGateError(
                "cleared document is missing a source_url"
            )
        if not attribution:
            raise PermissionGateError(
                "cleared document is missing attribution_text"
            )
        return status

    if status == "public_domain":
        if not license_val:
            raise PermissionGateError(
                "public_domain document is missing a non-empty license"
            )
        if not public_domain_basis:
            raise PermissionGateError(
                "public_domain document is missing a non-empty public_domain_basis"
            )
        if public_domain_basis not in PUBLIC_DOMAIN_BASES:
            raise PermissionGateError(
                f"public_domain_basis={public_domain_basis!r} is not a recognized basis; "
                f"expected one of {sorted(PUBLIC_DOMAIN_BASES)}"
            )
        return status

    if status in {"pending", "restricted"}:
        raise PermissionGateError(
            f"permission_status={status!r} is not permitted for ingestion"
        )

    raise PermissionGateError(
        f"unknown permission_status={status!r}; expected synthetic, cleared, or public_domain"
    )
