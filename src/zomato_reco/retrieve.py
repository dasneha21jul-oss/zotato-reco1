"""Hard filters: location, cuisine, budget, min rating."""

from __future__ import annotations

from zomato_reco.catalog import Catalog, budget_cost_bounds
from zomato_reco.config import Settings, get_settings
from zomato_reco.schemas import NormalizedPreferences, Restaurant


def retrieve_candidates(
    catalog: Catalog,
    preferences: NormalizedPreferences,
    *,
    settings: Settings | None = None,
) -> list[Restaurant]:
    """Apply AND filters; do not rank or call the LLM."""
    return catalog.filter(preferences, settings=settings)


def applied_filters(
    preferences: NormalizedPreferences,
    *,
    settings: Settings | None = None,
) -> dict:
    """Filter metadata for API responses."""
    cfg = settings or get_settings()
    cost_min, cost_max = budget_cost_bounds(
        preferences.budget,
        low_max=cfg.budget_low_max,
        medium_max=cfg.budget_medium_max,
    )
    return {
        "location": preferences.location,
        "budget": preferences.budget,
        "cuisine": preferences.cuisine,
        "min_rating": preferences.min_rating,
        "cost_min": cost_min,
        "cost_max": cost_max,
    }


def build_relax_hint(preferences: NormalizedPreferences) -> str:
    """Hint when zero rows match — never silently widen filters."""
    suggestions: list[str] = []
    if preferences.cuisine:
        suggestions.append("drop or broaden cuisine")
    if preferences.min_rating > 0:
        suggestions.append("lower the minimum rating")
    suggestions.append("widen budget")
    active = [
        f"location={preferences.location}",
        f"budget={preferences.budget}",
    ]
    if preferences.cuisine:
        active.append(f"cuisine={preferences.cuisine}")
    if preferences.min_rating > 0:
        active.append(f"min_rating={preferences.min_rating}")
    return (
        "No restaurants matched "
        + ", ".join(active)
        + ". Try: "
        + "; ".join(suggestions)
        + "."
    )
