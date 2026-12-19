from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EntityType = Literal[
    "party",
    "arbitrator",
    "contract_clause",
    "legal_concept",
    "case_citation",
]

RelationshipType = Literal[
    "DISPUTE_BETWEEN",
    "PARTY_TO",
    "ARBITRATOR_IN",
    "APPLIES_CONCEPT",
    "CITES",
    "CO_OCCURS_WITH",
    "RELATED_TO",
]

ENTITY_TYPES: set[str] = {
    "party",
    "arbitrator",
    "contract_clause",
    "legal_concept",
    "case_citation",
}
RELATIONSHIP_TYPES: set[str] = {
    "DISPUTE_BETWEEN",
    "PARTY_TO",
    "ARBITRATOR_IN",
    "APPLIES_CONCEPT",
    "CITES",
    "CO_OCCURS_WITH",
    "RELATED_TO",
}


class ExtractedEntity(BaseModel):
    """One entity mention proposed by an extractor.

    Offsets are deliberately absent here. They are computed against the source
    chunk text after validation so an extractor cannot invent provenance.
    """

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=2, max_length=200)
    type: EntityType
    evidence: str | None = Field(default=None, max_length=2000)

    @field_validator("name", "evidence")
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(str(value).split()).strip()
        return cleaned or None


class ExtractedRelationship(BaseModel):
    """One relationship proposed between two entity mentions."""

    model_config = ConfigDict(extra="ignore")

    source: str = Field(min_length=2, max_length=200)
    target: str = Field(min_length=2, max_length=200)
    type: RelationshipType = "RELATED_TO"
    evidence: str | None = Field(default=None, max_length=2000)

    @field_validator("source", "target", "evidence")
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(str(value).split()).strip()
        return cleaned or None


class ExtractionPayload(BaseModel):
    """Validated, still unprovenanced output from an entity extractor."""

    model_config = ConfigDict(extra="ignore")

    entities: list[ExtractedEntity] = Field(default_factory=list)
    relationships: list[ExtractedRelationship] = Field(default_factory=list)

    def relationship_endpoints(self) -> set[str]:
        names = {_name_key(entity.name) for entity in self.entities}
        for relationship in self.relationships:
            names.add(_name_key(relationship.source))
            names.add(_name_key(relationship.target))
        return names


def _name_key(value: str) -> str:
    """Case/whitespace/punctuation-insensitive key used inside one chunk."""

    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


class ProvenancedEntity(BaseModel):
    """An entity mention with offsets that exactly slice the source chunk."""

    name: str
    type: EntityType
    evidence: str | None = None
    char_start: int
    char_end: int
    evidence_text: str


class ProvenancedRelationship(BaseModel):
    """A relationship with exact supporting offsets in the source chunk."""

    source: str
    target: str
    type: RelationshipType
    char_start: int
    char_end: int
    evidence_text: str


class ProvenancedExtraction(BaseModel):
    """Extractor output that can safely be persisted with provenance."""

    entities: list[ProvenancedEntity] = Field(default_factory=list)
    relationships: list[ProvenancedRelationship] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
