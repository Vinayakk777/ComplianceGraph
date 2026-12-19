from __future__ import annotations

from app.hybrid_search import _normalize_rank


def test_normalize_rank_scales_to_unit_interval() -> None:
    scores = [0.0, 0.5, 1.0]
    assert _normalize_rank(scores) == [0.0, 0.5, 1.0]


def test_normalize_rank_all_equal_returns_half() -> None:
    assert _normalize_rank([3.0, 3.0, 3.0]) == [0.5, 0.5, 0.5]


def test_normalize_rank_single_value() -> None:
    assert _normalize_rank([42.0]) == [0.5]


def test_normalize_rank_empty() -> None:
    assert _normalize_rank([]) == []
