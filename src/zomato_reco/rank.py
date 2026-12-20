"""Heuristic shortlist / fallback ranking."""

from __future__ import annotations

import math

from zomato_reco.schemas import NormalizedPreferences, Restaurant


def _cuisine_token_hits(cuisines: list[str], cuisine_pref: str | None) -> int:
    if not cuisine_pref:
        return 0
    needle = cuisine_pref.casefold()
    return sum(1 for token in cuisines if needle in token.casefold())


def heuristic_score(
    restaurant: Restaurant,
    preferences: NormalizedPreferences,
) -> float:
    rating_or_zero = restaurant.rating if restaurant.rating is not None else 0.0
    score = rating_or_zero * math.log(1 + max(0, restaurant.votes))
    score += 0.15 * _cuisine_token_hits(restaurant.cuisines, preferences.cuisine)

    notes = (preferences.notes or "").casefold()
    if restaurant.online_order and "delivery" in notes:
        score += 0.05
    if restaurant.book_table and ("booking" in notes or "family" in notes):
        score += 0.05
    return score


def heuristic_rank(
    restaurants: list[Restaurant],
    preferences: NormalizedPreferences,
    *,
    limit: int = 15,
) -> list[Restaurant]:
    """Score survivors and keep the top `limit` for the LLM or fallback.

    Ties break by votes (desc), then name (asc).
    """
    if limit <= 0 or not restaurants:
        return []

    scored = sorted(
        restaurants,
        key=lambda r: (
            -heuristic_score(r, preferences),
            -r.votes,
            r.name.casefold(),
        ),
    )
    return scored[:limit]
