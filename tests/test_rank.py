"""Phase 2 tests: heuristic ranking."""

from __future__ import annotations

import pytest

from zomato_reco.rank import heuristic_rank, heuristic_score
from zomato_reco.schemas import NormalizedPreferences, Restaurant


def _rest(**overrides: object) -> Restaurant:
    base = {
        "id": "rest_x",
        "name": "Place",
        "location": "Banashankari",
        "cuisines": ["Italian"],
        "rating": 4.0,
        "votes": 100,
        "cost_for_two": 500,
        "online_order": False,
        "book_table": False,
    }
    base.update(overrides)
    return Restaurant(**base)  # type: ignore[arg-type]


def test_heuristic_rank_orders_by_score_then_votes_then_name() -> None:
    prefs = NormalizedPreferences(location="Banashankari", budget="medium")
    restaurants = [
        _rest(id="a", name="Alpha", rating=4.0, votes=10),
        _rest(id="b", name="Beta", rating=4.5, votes=10),
        _rest(id="c", name="Charlie", rating=4.5, votes=200),
    ]
    ranked = heuristic_rank(restaurants, prefs, limit=15)
    assert [r.id for r in ranked] == ["c", "b", "a"]


def test_heuristic_rank_respects_limit() -> None:
    prefs = NormalizedPreferences(location="Banashankari", budget="medium")
    restaurants = [_rest(id=f"r{i}", name=f"N{i}", votes=i) for i in range(20)]
    ranked = heuristic_rank(restaurants, prefs, limit=15)
    assert len(ranked) == 15


def test_null_rating_scores_as_zero() -> None:
    prefs = NormalizedPreferences(location="Banashankari", budget="medium")
    null_rated = _rest(id="n", name="New", rating=None, votes=1000)
    rated = _rest(id="r", name="Rated", rating=3.0, votes=10)
    ranked = heuristic_rank([null_rated, rated], prefs, limit=2)
    assert ranked[0].id == "r"
    assert heuristic_score(null_rated, prefs) == 0.0


def test_cuisine_token_hits_boost() -> None:
    prefs = NormalizedPreferences(
        location="Banashankari",
        budget="medium",
        cuisine="Indian",
    )
    multi = _rest(
        id="m",
        name="Multi",
        cuisines=["North Indian", "South Indian"],
        rating=4.0,
        votes=10,
    )
    single = _rest(
        id="s",
        name="Single",
        cuisines=["Italian"],
        rating=4.0,
        votes=10,
    )
    assert heuristic_score(multi, prefs) > heuristic_score(single, prefs)


def test_notes_delivery_and_family_boosts() -> None:
    prefs = NormalizedPreferences(
        location="Banashankari",
        budget="medium",
        notes="need delivery and family booking",
    )
    boosted = _rest(
        id="b",
        name="Boosted",
        online_order=True,
        book_table=True,
        rating=4.0,
        votes=10,
    )
    plain = _rest(
        id="p",
        name="Plain",
        online_order=False,
        book_table=False,
        rating=4.0,
        votes=10,
    )
    assert heuristic_score(boosted, prefs) == pytest.approx(
        heuristic_score(plain, prefs) + 0.10
    )


def test_tie_break_by_name() -> None:
    prefs = NormalizedPreferences(location="Banashankari", budget="medium")
    a = _rest(id="1", name="Zebra", rating=4.0, votes=10)
    b = _rest(id="2", name="Alpha", rating=4.0, votes=10)
    ranked = heuristic_rank([a, b], prefs, limit=2)
    assert [r.name for r in ranked] == ["Alpha", "Zebra"]
