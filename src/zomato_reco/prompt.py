"""Build system + user messages for the LLM ranker."""

from __future__ import annotations

import json
from typing import Any

from zomato_reco.schemas import NormalizedPreferences, Restaurant

SYSTEM_PROMPT = """\
You recommend Bangalore restaurants only from the JSON candidates provided.
You must return a single JSON object matching this schema:
{"summary": string, "recommendations": [{"restaurant_id": string, "restaurant_name": string, "rank": number, "explanation": string}]}
Rules:
- Every restaurant_id must be copied exactly from the candidate list.
- restaurant_name must be the exact name of the candidate with that restaurant_id.
- Each explanation must describe only the restaurant named in its entry; \
never reuse another candidate's rating, cost, or votes.
- Do not invent or change names, ratings, costs, or cuisines.
- Rank at most 5 restaurants (rank 1 is best).
- Each explanation is 1–2 sentences and must cite a concrete field \
(cuisine, cost, rating, votes, rest type, liked dishes, or the user's notes).
- If notes cannot be verified from the candidate fields, say the catalog does not confirm that preference.
- summary is one or two sentences across the set, or an empty string.
Return JSON only — no markdown fences, no prose outside the JSON object.
"""


def candidate_payload(restaurant: Restaurant) -> dict[str, Any]:
    """Serving fields sent to the model (facts stay catalog-owned)."""
    dish = restaurant.dish_liked
    if dish is not None and len(dish) > 180:
        dish = dish[:180]
    return {
        "id": restaurant.id,
        "name": restaurant.name,
        "location": restaurant.location,
        "cuisines": list(restaurant.cuisines),
        "rating": restaurant.rating,
        "votes": restaurant.votes,
        "cost_for_two": restaurant.cost_for_two,
        "rest_type": restaurant.rest_type,
        "online_order": restaurant.online_order,
        "book_table": restaurant.book_table,
        "dish_liked": dish,
        "listed_in_type": restaurant.listed_in_type,
    }


def build_messages(
    preferences: NormalizedPreferences,
    candidates: list[Restaurant],
) -> list[dict[str, str]]:
    """Return chat messages; candidates must already be shortlisted."""
    prefs_payload = {
        "location": preferences.location,
        "budget": preferences.budget or "any",
        "cuisine": preferences.cuisine,
        "min_rating": preferences.min_rating,
        "notes": preferences.notes,
    }
    user_body = {
        "preferences": prefs_payload,
        "candidates": [candidate_payload(r) for r in candidates],
    }
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                "Rank and explain the best matches for these preferences "
                "using only the candidates.\n"
                + json.dumps(user_body, ensure_ascii=False)
            ),
        },
    ]
