from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.config import (
    GRAPHRAG_RESOLUTION_USE_LLM,
    GROQ_API_KEY,
    GROQ_BASE_URL,
    GROQ_MODEL,
    LLM_TIMEOUT_SECONDS,
)
from app.db import connect

HONORIFICS = {
    "mr",
    "mrs",
    "ms",
    "miss",
    "dr",
    "prof",
    "professor",
    "justice",
    "hon",
    "honourable",
    "honorable",
    "sir",
    "dame",
    "lady",
    "lord",
    "judge",
}
CORPORATE_SUFFIXES = {
    "llp",
    "ltd",
    "limited",
    "inc",
    "incorporated",
    "plc",
    "llc",
    "co",
    "company",
    "corp",
    "corporation",
}
PARTY_TYPES = {"party", "arbitrator"}
_SECTION_ACT_ALIASES: list[tuple[str, str]] = [
    (
        r"central\s+goods\s+and\s+services\s+tax\s+act(?:\s*,?\s*2017)?",
        "cgst act 2017",
    ),
    (r"\bcgst\s+act(?:\s*,?\s*2017)?", "cgst act 2017"),
    (r"\bcgst\b", "cgst act 2017"),
    (
        r"integrated\s+goods\s+and\s+services\s+tax\s+act(?:\s*,?\s*2017)?",
        "igst act 2017",
    ),
    (r"\bigst\s+act(?:\s*,?\s*2017)?", "igst act 2017"),
    (r"\bigst\b", "igst act 2017"),
    (
        r"state\s+goods\s+and\s+services\s+tax\s+act(?:\s*,?\s*2017)?",
        "sgst act 2017",
    ),
    (r"\bsgst\s+act(?:\s*,?\s*2017)?", "sgst act 2017"),
    (
        r"union\s+territory\s+goods\s+and\s+services\s+tax\s+act"
        r"(?:\s*,?\s*2017)?",
        "utgst act 2017",
    ),
    (r"\butgst\s+act(?:\s*,?\s*2017)?", "utgst act 2017"),
    (
        r"employees['\u2019]?\s+provident\s+funds?\s+and\s+miscellaneous\s+"
        r"provisions\s+act(?:\s*,?\s*1952)?",
        "epf act 1952",
    ),
    (r"\bepf\s*(?:&|and)\s*mp\s*act(?:\s*,?\s*1952)?", "epf act 1952"),
    (r"\bepf\s+act(?:\s*,?\s*1952)?", "epf act 1952"),
    (
        r"employees['\u2019]?\s+provident\s+funds?\s+scheme(?:\s*,?\s*1952)?",
        "epf scheme 1952",
    ),
    (r"\bepf\s+scheme(?:\s*,?\s*1952)?", "epf scheme 1952"),
    (r"employees['\u2019]?\s+pension\s+scheme(?:\s*,?\s*1995)?", "eps 1995"),
    (
        r"employees['\u2019]?\s+deposit\s+linked\s+insurance\s+scheme"
        r"(?:\s*,?\s*1976)?",
        "edli scheme 1976",
    ),
]


def _canonical_circular_notification(name: str, entity_type: str) -> str | None:
    """Canonical (kind, number, year) key for Circular / Notification names."""

    text = unicodedata.normalize("NFKC", name).casefold()
    kind = "circular" if entity_type == "Circular" else "notification"
    match = re.search(
        r"(?<!\d)(\d{1,4})\s*/\s*(\d{1,2})\s*/\s*(\d{4})(?!\d)", text
    )
    if match:
        number = f"{int(match.group(1))}/{int(match.group(2))}"
        year = match.group(3)
    else:
        match = re.search(r"(?<!\d)(\d{1,4})\s*/\s*(\d{4})(?!\d)", text)
        if not match:
            return None
        number = str(int(match.group(1)))
        year = match.group(2)
    return f"{kind}:{number}:{year}"


def _canonical_section(name: str) -> str | None:
    """Canonical (act, section_number) key for Section references."""

    text = unicodedata.normalize("NFKC", name).casefold()
    match = re.search(
        r"(?<![a-z])(?:section|sec\.?|s\.)\s*"
        r"(\d+[a-z]?(?:\s*\(\s*\d+[a-z]?\s*\))?)",
        text,
    )
    if not match:
        return None
    number = re.sub(r"\s+", "", match.group(1))
    act = ""
    for pattern, canonical in _SECTION_ACT_ALIASES:
        if re.search(pattern, text):
            act = canonical
            break
    if not act:
        act_match = re.search(
            r"\bof\s+(?:the\s+)?"
            r"([a-z][a-z\s,&.\u2019'\-]{2,60}?(?:act|scheme|rules?)"
            r"(?:\s*,?\s*\d{4})?)",
            text,
        )
        if act_match:
            act = re.sub(r"\s+", " ", act_match.group(1)).strip(" ,.")
    return f"section:{act}:{number}"


def _canonical_hsn(name: str) -> str | None:
    """Resolve HSN codes by their exact digits."""

    text = unicodedata.normalize("NFKC", name)
    match = re.search(r"(?<!\d)(\d{4,8})(?!\d)", text)
    if not match:
        return None
    return match.group(1)


def _canonical_rule(name: str) -> str | None:
    """Canonical rule key for Rule references such as Rule 36(4)."""

    text = unicodedata.normalize("NFKC", name).casefold()
    match = re.search(
        r"(?<![a-z])(?:pf\s+)?rule\s*[:.]?\s*"
        r"(\d+[a-z]?(?:\s*\([^)]{1,12}\))?)",
        text,
    )
    if not match:
        match = re.search(r"(\d+[a-z]?(?:\s*\([^)]{1,12}\))?)", text)
    if not match:
        return None
    number = re.sub(r"\s+", "", match.group(1))
    return f"rule:{number}"


RESOLUTION_PROMPT = """You resolve duplicate entity names extracted from a legal corpus.

For each numbered pair, decide whether both names refer to the same real entity.
Use only the names and types provided. Be conservative: different parties,
different case citations, and generic concepts are not the same entity.

Return only JSON:
{"matches": [{"index": 0, "same_entity": true, "confidence": 0.0, "reason": "short reason"}]}"""


class ResolutionError(RuntimeError):
    """Raised when entity resolution cannot complete."""


class MatchConfirmer(Protocol):
    name: str
    model: str | None
    llm_used: bool

    def confirm(
        self, pairs: list[tuple[str, str, str]]
    ) -> list[tuple[bool, float] | None]: ...


@dataclass(frozen=True)
class EntityMention:
    id: int
    name: str
    entity_type: str
    doc_id: str
    chunk_id: int
    char_start: int
    char_end: int
    evidence_text: str


def normalize_entity_name(name: str, entity_type: str) -> str:
    """Deterministic comparison key for a mention name.

    Case folding, whitespace normalization, punctuation removal, honorific and
    leading-initial stripping for parties/arbitrators, and corporate suffix
    stripping make "A. Rao" and "RAO" compare equal, while distinct case
    citations remain distinct.
    """

    if entity_type in {"Circular", "Notification"}:
        canonical = _canonical_circular_notification(name, entity_type)
        if canonical:
            return canonical
    elif entity_type == "Section":
        canonical = _canonical_section(name)
        if canonical:
            return canonical
    elif entity_type == "HSN":
        canonical = _canonical_hsn(name)
        if canonical:
            return canonical
    elif entity_type == "Rule":
        canonical = _canonical_rule(name)
        if canonical:
            return canonical

    text = unicodedata.normalize("NFKC", name).casefold()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    tokens = [token for token in text.split() if token]

    if entity_type in PARTY_TYPES:
        while tokens and tokens[0].rstrip(".") in HONORIFICS:
            tokens.pop(0)
        while len(tokens) > 1 and len(tokens[0]) == 1:
            tokens.pop(0)
        while tokens and tokens[-1] in CORPORATE_SUFFIXES:
            tokens.pop()
    return " ".join(tokens)


def exact_entity_key(name: str) -> str:
    """Case/whitespace key that keeps punctuation differences visible."""

    return " ".join(name.casefold().split())


def _tokens(name: str, entity_type: str) -> set[str]:
    return set(normalize_entity_name(name, entity_type).split())


def _ambiguous_score(left: str, right: str, entity_type: str) -> float | None:
    """Score a near-match that deterministic rules do not settle."""

    if entity_type not in PARTY_TYPES | {"legal_concept", "contract_clause"}:
        return None
    left_norm = normalize_entity_name(left, entity_type)
    right_norm = normalize_entity_name(right, entity_type)
    if not left_norm or not right_norm or left_norm == right_norm:
        return None
    left_tokens = set(left_norm.split())
    right_tokens = set(right_norm.split())
    if not left_tokens or not right_tokens:
        return None
    intersection = left_tokens & right_tokens
    union = left_tokens | right_tokens
    jaccard = len(intersection) / len(union)
    subset = (
        left_tokens < right_tokens or right_tokens < left_tokens
    )
    if jaccard >= 0.6 or (subset and len(intersection) >= 1):
        return round(jaccard, 4)
    return None


def _retry_delay(response: httpx.Response) -> float:
    header = response.headers.get("retry-after")
    if header:
        try:
            return min(max(float(header), 0.25), 15.0)
        except ValueError:
            pass
    match = re.search(r"try again in ([\d.]+)s", response.text, re.IGNORECASE)
    if match:
        return min(max(float(match.group(1)), 0.25), 15.0)
    return 2.0


class GroqMatchConfirmer:
    """Optional LLM check for ambiguous near-matches."""

    name = "groq"
    model = GROQ_MODEL
    llm_used = True

    def __init__(
        self,
        *,
        api_key: str = GROQ_API_KEY,
        model: str = GROQ_MODEL,
        base_url: str = GROQ_BASE_URL,
        timeout: float = LLM_TIMEOUT_SECONDS,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ResolutionError(
                "GROQ_API_KEY is not set; entity resolution will stay deterministic"
            )
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout, transport=transport
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def confirm(
        self, pairs: list[tuple[str, str, str]]
    ) -> list[tuple[bool, float] | None]:
        if not pairs:
            return []
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": RESOLUTION_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "pairs": [
                                {
                                    "index": index,
                                    "left": left,
                                    "right": right,
                                    "type": entity_type,
                                }
                                for index, (left, right, entity_type) in enumerate(
                                    pairs
                                )
                            ]
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "temperature": 0.0,
            "max_tokens": 2500,
            "reasoning_effort": "low",
            "response_format": {"type": "json_object"},
        }
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            response = self._client.post(url, headers=headers, json=payload)
            for _ in range(3):
                if response.status_code != 429:
                    break
                time.sleep(_retry_delay(response))
                response = self._client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise ResolutionError(f"resolution request failed: {exc}") from exc
        if response.status_code == 400 and "response_format" in response.text:
            payload.pop("response_format", None)
            response = self._client.post(url, headers=headers, json=payload)
        if response.status_code >= 400:
            raise ResolutionError(
                f"resolution HTTP {response.status_code}: {response.text[:300]}"
            )
        try:
            content = response.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ResolutionError(
                "resolution returned an invalid JSON response"
            ) from exc

        results: list[tuple[bool, float] | None] = [None] * len(pairs)
        for item in data.get("matches", []):
            try:
                index = int(item["index"])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= index < len(results):
                results[index] = (
                    bool(item.get("same_entity")),
                    float(item.get("confidence") or 0.0),
                )
        return results


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, value: int) -> int:
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left: int, right: int) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return
        if self.rank[left_root] < self.rank[right_root]:
            left_root, right_root = right_root, left_root
        self.parent[right_root] = left_root
        if self.rank[left_root] == self.rank[right_root]:
            self.rank[left_root] += 1


def _load_mentions(
    conn, doc_ids: set[str] | None = None
) -> list[EntityMention]:
    sql = """
        SELECT id, name, entity_type, doc_id, chunk_id, char_start, char_end,
               evidence_text
        FROM graphrag_entities
    """
    params: tuple[Any, ...] = ()
    if doc_ids is not None:
        sql += " WHERE doc_id = ANY(%s)"
        params = (sorted(doc_ids),)
    sql += " ORDER BY id"
    rows = conn.execute(sql, params).fetchall()
    return [
        EntityMention(
            id=int(row["id"]),
            name=str(row["name"]),
            entity_type=str(row["entity_type"]),
            doc_id=str(row["doc_id"]),
            chunk_id=int(row["chunk_id"]),
            char_start=int(row["char_start"]),
            char_end=int(row["char_end"]),
            evidence_text=str(row["evidence_text"]),
        )
        for row in rows
    ]


def _canonical_sort_key(mention: EntityMention) -> tuple[int, int, int]:
    normalized = normalize_entity_name(mention.name, mention.entity_type)
    return (-len(normalized.split()), -len(mention.name), mention.id)


def resolve_entities(
    *,
    conn=None,
    use_llm: bool | None = None,
    llm: MatchConfirmer | None = None,
    doc_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Cluster entity mentions into canonical entities.

    Deterministic exact/normalized matching always runs. Ambiguous near
    matches are only merged when an LLM confirms them, and the returned stats
    state whether the LLM actually ran.

    ``doc_ids`` scopes resolution to those documents. Passing it is how a
    capped extraction run keeps resolution consistent with the documents it
    actually processed.
    """

    owns_conn = conn is None
    conn = conn or connect()
    stats: dict[str, Any] = {
        "entities_seen": 0,
        "canonical_entities": 0,
        "aliases_merged": 0,
        "exact_merges": 0,
        "normalized_merges": 0,
        "llm_confirmed_merges": 0,
        "ambiguous_candidates": 0,
        "llm_used": False,
        "model": None,
        "scoped_documents": len(doc_ids) if doc_ids is not None else None,
        "errors": [],
    }
    confirmer = llm
    if use_llm is None:
        use_llm = bool(GROQ_API_KEY) and GRAPHRAG_RESOLUTION_USE_LLM
    if use_llm and confirmer is None and GROQ_API_KEY:
        try:
            confirmer = GroqMatchConfirmer()
        except ResolutionError as exc:
            stats["errors"].append(str(exc))
            confirmer = None
    if not use_llm:
        confirmer = None

    try:
        mentions = _load_mentions(conn, doc_ids)
        stats["entities_seen"] = len(mentions)
        if not mentions:
            if doc_ids is None:
                conn.execute("DELETE FROM graphrag_entity_aliases")
                conn.commit()
            return stats

        union = _UnionFind(len(mentions))

        # Deterministic pass: exact normalized name plus entity type.
        exact_groups: dict[tuple[str, str], int] = {}
        for index, mention in enumerate(mentions):
            key = (
                normalize_entity_name(mention.name, mention.entity_type),
                mention.entity_type,
            )
            if not key[0]:
                continue
            if key in exact_groups:
                union.union(exact_groups[key], index)
            else:
                exact_groups[key] = index

        # Ambiguous pass: collect cluster-level near matches and optionally ask
        # the LLM. Without a key they stay separate and are reported.
        cluster_members: dict[int, list[int]] = {}
        for index in range(len(mentions)):
            cluster_members.setdefault(union.find(index), []).append(index)

        roots = sorted(cluster_members)
        candidates: list[tuple[int, int, float, str, str, str]] = []
        for left_pos, left_root in enumerate(roots):
            left_index = cluster_members[left_root][0]
            left = mentions[left_index]
            for right_root in roots[left_pos + 1 :]:
                right_index = cluster_members[right_root][0]
                right = mentions[right_index]
                if left.entity_type != right.entity_type:
                    continue
                score = _ambiguous_score(
                    left.name, right.name, left.entity_type
                )
                if score is None:
                    continue
                stats["ambiguous_candidates"] += 1
                candidates.append(
                    (
                        left_root,
                        right_root,
                        score,
                        left.name,
                        right.name,
                        left.entity_type,
                    )
                )

        if confirmer is not None and candidates:
            pairs = [(item[3], item[4], item[5]) for item in candidates]
            try:
                decisions = confirmer.confirm(pairs)
                stats["llm_used"] = True
                stats["model"] = getattr(confirmer, "model", None)
                for candidate, decision in zip(candidates, decisions):
                    if decision is None:
                        continue
                    confirmed, _confidence = decision
                    if confirmed:
                        union.union(candidate[0], candidate[1])
                        stats["llm_confirmed_merges"] += 1
            except Exception as exc:  # noqa: BLE001 - optional LLM boundary
                stats["errors"].append(f"LLM confirmation failed: {exc}")

        # Recompute final clusters.
        final_members: dict[int, list[int]] = {}
        for index in range(len(mentions)):
            final_members.setdefault(union.find(index), []).append(index)

        mention_ids = [mention.id for mention in mentions]
        if doc_ids is None:
            conn.execute("DELETE FROM graphrag_entity_aliases")
            conn.execute("UPDATE graphrag_entities SET canonical_entity_id = id")
        else:
            conn.execute(
                """
                DELETE FROM graphrag_entity_aliases
                WHERE alias_entity_id = ANY(%s)
                """,
                (mention_ids,),
            )
            conn.execute(
                """
                UPDATE graphrag_entities SET canonical_entity_id = id
                WHERE id = ANY(%s)
                """,
                (mention_ids,),
            )

        canonical_total = 0
        for members in final_members.values():
            ordered = sorted(
                (mentions[index] for index in members),
                key=_canonical_sort_key,
            )
            canonical = ordered[0]
            canonical_total += 1
            for mention in ordered:
                if mention.id == canonical.id:
                    match_type = "canonical"
                    score = 1.0
                elif exact_entity_key(mention.name) == exact_entity_key(
                    canonical.name
                ):
                    match_type = "exact"
                    score = 1.0
                elif normalize_entity_name(
                    mention.name, mention.entity_type
                ) == normalize_entity_name(
                    canonical.name, canonical.entity_type
                ):
                    match_type = "normalized"
                    score = 1.0
                else:
                    match_type = "llm_confirmed"
                    score = _ambiguous_score(
                        mention.name, canonical.name, mention.entity_type
                    ) or 0.6

                if match_type == "exact":
                    stats["exact_merges"] += 1
                elif match_type == "normalized":
                    stats["normalized_merges"] += 1
                elif match_type == "llm_confirmed":
                    stats["llm_confirmed_merges"] += 1
                if mention.id != canonical.id:
                    stats["aliases_merged"] += 1

                conn.execute(
                    """
                    INSERT INTO graphrag_entity_aliases (
                        canonical_entity_id, alias_entity_id, alias_name,
                        match_type, match_score
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        canonical.id,
                        mention.id,
                        mention.name,
                        match_type,
                        score,
                    ),
                )
                conn.execute(
                    """
                    UPDATE graphrag_entities
                    SET canonical_entity_id = %s
                    WHERE id = %s
                    """,
                    (canonical.id, mention.id),
                )

        stats["canonical_entities"] = canonical_total
        # The LLM merge count above counts confirmed pairs; report the number
        # of aliases that ended up in that bucket instead.
        scope_clause = ""
        count_params: tuple[Any, ...] = ()
        if doc_ids is not None:
            scope_clause = "WHERE e.doc_id = ANY(%s)"
            count_params = (sorted(doc_ids),)
        llm_scope = "AND e.doc_id = ANY(%s)" if doc_ids is not None else ""
        stats["llm_confirmed_merges"] = int(
            conn.execute(
                f"""
                SELECT count(*) AS c
                FROM graphrag_entity_aliases a
                JOIN graphrag_entities e ON e.id = a.alias_entity_id
                WHERE a.match_type = 'llm_confirmed'
                {llm_scope}
                """,
                count_params,
            ).fetchone()["c"]
        )
        # Recompute exact/normalized alias counts from what was persisted.
        counts = {
            row["match_type"]: int(row["c"])
            for row in conn.execute(
                f"""
                SELECT a.match_type, count(*) AS c
                FROM graphrag_entity_aliases a
                JOIN graphrag_entities e ON e.id = a.alias_entity_id
                {scope_clause}
                GROUP BY a.match_type
                """,
                count_params,
            ).fetchall()
        }
        stats["exact_merges"] = counts.get("exact", 0)
        stats["normalized_merges"] = counts.get("normalized", 0)
        stats["llm_confirmed_merges"] = counts.get("llm_confirmed", 0)
        stats["aliases_merged"] = sum(
            value for key, value in counts.items() if key != "canonical"
        )
        conn.commit()
        return stats
    finally:
        close = getattr(confirmer, "close", None)
        if callable(close):
            close()
        if owns_conn:
            conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Resolve GraphRAG entity aliases")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Use only deterministic exact/normalized matching",
    )
    args = parser.parse_args()
    try:
        stats = resolve_entities(use_llm=not args.no_llm)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"RESOLUTION FAILED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(stats, indent=2, default=str))
    return 0 if not stats["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
