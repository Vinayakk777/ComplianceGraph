from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.permissions import PUBLIC_DOMAIN_BASES, PermissionGateError


class DocumentAdapterError(PermissionGateError):
    """Raised when a document cannot be adapted for ingestion or retrieval."""


@dataclass(frozen=True)
class DocumentAdapter:
    """Adapts a manifest row into a permission-checked document record.

    Rules:
      - synthetic: accepted without a permission reference.
      - cleared: accepted only when permission_ref is non-empty.
      - public_domain: accepted only when license and public_domain_basis are present and valid.
      - pending / restricted / unknown / empty: rejected.

    The adapter never scrapes, downloads, or ingests real judgments, and never
    claims a real source is cleared.
    """

    status: str
    permission_ref: str | None
    source_url: str | None
    attribution_text: str | None
    source_type: str
    synthetic_notice: str | None
    license: str | None = None
    public_domain_basis: str | None = None

    @classmethod
    def from_row(cls, row: dict[str, str]) -> DocumentAdapter:
        status = (row.get("permission_status") or "").strip().lower()
        permission_ref = (row.get("permission_ref") or "").strip() or None
        source_url = (row.get("source_url") or "").strip() or None
        attribution_text = (row.get("attribution_text") or "").strip() or None
        source_type = (row.get("source_type") or "").strip()
        synthetic_notice = (row.get("synthetic_notice") or "").strip() or None
        license_val = (row.get("license") or "").strip() or None
        public_domain_basis = (row.get("public_domain_basis") or "").strip() or None

        if status == "synthetic":
            if source_type != "synthetic":
                raise DocumentAdapterError(
                    "synthetic rows must use source_type=synthetic"
                )
            if not source_url or not source_url.startswith("synthetic://"):
                raise DocumentAdapterError(
                    "synthetic source_url must start with synthetic://"
                )
            return cls(
                status=status,
                permission_ref=None,
                source_url=source_url,
                attribution_text=attribution_text,
                source_type=source_type,
                synthetic_notice=synthetic_notice,
                license=None,
                public_domain_basis=None,
            )

        if status == "cleared":
            if not permission_ref:
                raise DocumentAdapterError(
                    "cleared document requires a non-empty permission_ref"
                )
            if not source_url:
                raise DocumentAdapterError(
                    "cleared document requires a source_url"
                )
            if not attribution_text:
                raise DocumentAdapterError(
                    "cleared document requires attribution_text"
                )
            return cls(
                status=status,
                permission_ref=permission_ref,
                source_url=source_url,
                attribution_text=attribution_text,
                source_type=source_type,
                synthetic_notice=synthetic_notice,
                license=None,
                public_domain_basis=None,
            )

        if status == "public_domain":
            if not license_val:
                raise DocumentAdapterError(
                    "public_domain document requires a non-empty license"
                )
            if not public_domain_basis:
                raise DocumentAdapterError(
                    "public_domain document requires a non-empty public_domain_basis"
                )
            if public_domain_basis not in PUBLIC_DOMAIN_BASES:
                raise DocumentAdapterError(
                    f"public_domain_basis={public_domain_basis!r} is not a recognized basis; "
                    f"expected one of {sorted(PUBLIC_DOMAIN_BASES)}"
                )
            return cls(
                status=status,
                permission_ref=None,
                source_url=source_url,
                attribution_text=attribution_text,
                source_type=source_type,
                synthetic_notice=synthetic_notice,
                license=license_val,
                public_domain_basis=public_domain_basis,
            )

        if status in {"pending", "restricted"}:
            raise DocumentAdapterError(
                f"permission_status={status!r} is not permitted for ingestion"
            )

        raise DocumentAdapterError(
            f"unknown permission_status={status!r}; expected synthetic, cleared, or public_domain"
        )

    def to_record(self) -> dict[str, Any]:
        """Return the ingestion record fields for this document."""

        return {
            "permission_status": self.status,
            "permission_ref": self.permission_ref,
            "source_url": self.source_url,
            "attribution_text": self.attribution_text,
            "source_type": self.source_type,
            "synthetic_notice": self.synthetic_notice,
            "license": self.license,
            "public_domain_basis": self.public_domain_basis,
        }

    def is_synthetic(self) -> bool:
        return self.status == "synthetic"

    def is_cleared(self) -> bool:
        return self.status == "cleared"

    def is_public_domain(self) -> bool:
        return self.status == "public_domain"
