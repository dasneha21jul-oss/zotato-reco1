"""Validate and normalize recommendation preferences."""

from __future__ import annotations

from typing import Any

from zomato_reco.schemas import Budget, NormalizedPreferences, PreferenceError

_VALID_BUDGETS: set[str] = {"low", "medium", "high"}


def _canonical_location(raw: str, known_locations: list[str]) -> str:
    needle = raw.strip()
    if not needle:
        raise PreferenceError("location is required")

    by_fold = {loc.casefold(): loc for loc in known_locations}
    exact = by_fold.get(needle.casefold())
    if exact is not None:
        return exact

    # Simple prefix suggestions only (query is a prefix of a known name).
    folded = needle.casefold()
    prefix_hits = [
        loc for loc in known_locations if loc.casefold().startswith(folded)
    ]
    if prefix_hits:
        suggestions = ", ".join(prefix_hits[:5])
        raise PreferenceError(
            f"Unknown location {needle!r}. Did you mean: {suggestions}? "
            "Locations are Bangalore neighborhoods only."
        )

    raise PreferenceError(
        f"Unknown location {needle!r}. "
        "This catalog only covers Bangalore neighborhoods "
        "(for example Banashankari, Indiranagar, Koramangala)."
    )


def parse_preferences(
    body: dict[str, Any],
    known_locations: list[str],
) -> NormalizedPreferences:
    """Normalize request body; raise PreferenceError on invalid input."""
    if not isinstance(body, dict):
        raise PreferenceError("request body must be an object")

    if "location" not in body or body.get("location") is None:
        raise PreferenceError("location is required")
    if "budget" not in body or body.get("budget") is None:
        raise PreferenceError("budget is required")

    location = _canonical_location(str(body["location"]), known_locations)

    budget_raw = str(body["budget"]).strip().casefold()
    if budget_raw not in _VALID_BUDGETS:
        raise PreferenceError("budget must be one of: low, medium, high")
    budget: Budget = budget_raw  # type: ignore[assignment]

    cuisine_raw = body.get("cuisine")
    cuisine: str | None
    if cuisine_raw is None:
        cuisine = None
    else:
        cuisine = str(cuisine_raw).strip() or None

    min_rating_raw = body.get("min_rating", 0)
    if min_rating_raw is None:
        min_rating_raw = 0
    try:
        min_rating = float(min_rating_raw)
    except (TypeError, ValueError) as exc:
        raise PreferenceError("min_rating must be a number between 0 and 5") from exc
    if min_rating < 0 or min_rating > 5:
        raise PreferenceError("min_rating must be between 0 and 5")

    notes_raw = body.get("notes")
    notes: str | None
    if notes_raw is None:
        notes = None
    else:
        notes = str(notes_raw)
        if len(notes) > 500:
            raise PreferenceError("notes must be at most 500 characters")
        notes = notes.strip() or None

    return NormalizedPreferences(
        location=location,
        budget=budget,
        cuisine=cuisine,
        min_rating=min_rating,
        notes=notes,
    )
