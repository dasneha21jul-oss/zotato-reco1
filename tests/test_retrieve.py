"""Phase 2 tests: preferences, catalog filters, budget edges."""

from __future__ import annotations

import polars as pl
import pytest

from zomato_reco.catalog import Catalog, budget_cost_bounds
from zomato_reco.config import Settings
from zomato_reco.preferences import parse_preferences
from zomato_reco.retrieve import applied_filters, build_relax_hint, retrieve_candidates
from zomato_reco.schemas import NormalizedPreferences, PreferenceError, Restaurant


def _fixture_frame() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "id": [
                "rest_a",
                "rest_b",
                "rest_c",
                "rest_d",
                "rest_e",
                "rest_f",
            ],
            "name": [
                "Onesta",
                "City Wide",
                "Budget Bites",
                "Mid Meal",
                "High End",
                "No Rate Cafe",
            ],
            "address": ["1", "2", "3", "4", "5", "6"],
            "location": [
                "Banashankari",
                "Indiranagar",
                "Banashankari",
                "Banashankari",
                "Banashankari",
                "Banashankari",
            ],
            "listed_in_city": [
                "Banashankari",
                "Bangalore",  # must NOT match location=Banashankari alone for rest_b
                "Banashankari",
                "Banashankari",
                "Banashankari",
                "Banashankari",
            ],
            "listed_in_type": ["Cafes"] * 6,
            "cuisines": [
                ["Pizza", "Cafe", "Italian"],
                ["North Indian"],
                ["Chinese"],
                ["Italian"],
                ["Italian"],
                ["Italian"],
            ],
            "rating": [4.6, 4.0, 3.5, 4.0, 4.8, None],
            "votes": [100, 50, 10, 20, 30, 5],
            "cost_for_two": [600, 500, 400, 401, 801, 500],
            "rest_type": ["Cafe"] * 6,
            "online_order": [True, False, True, True, False, True],
            "book_table": [False, True, False, True, True, False],
            "dish_liked": [None] * 6,
        }
    )


@pytest.fixture
def catalog() -> Catalog:
    return Catalog(_fixture_frame())


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        budget_low_max=400,
        budget_medium_max=800,
    )


def test_groq_settings_defaults() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.llm_base_url == "https://api.groq.com/openai/v1"
    assert settings.llm_model == "openai/gpt-oss-120b"
    assert settings.llm_configured is False


def test_parse_preferences_normalizes_location_and_budget(catalog: Catalog) -> None:
    prefs = parse_preferences(
        {
            "location": " banashankari ",
            "budget": "MEDIUM",
            "cuisine": " Italian ",
            "min_rating": "4.0",
            "notes": "family-friendly",
        },
        catalog.distinct_locations(),
    )
    assert prefs.location == "Banashankari"
    assert prefs.budget == "medium"
    assert prefs.cuisine == "Italian"
    assert prefs.min_rating == 4.0
    assert prefs.notes == "family-friendly"


def test_parse_preferences_unknown_location(catalog: Catalog) -> None:
    with pytest.raises(PreferenceError, match="Bangalore neighborhoods"):
        parse_preferences(
            {"location": "Delhi", "budget": "low"},
            catalog.distinct_locations(),
        )


def test_parse_preferences_prefix_suggestion(catalog: Catalog) -> None:
    with pytest.raises(PreferenceError, match="Did you mean"):
        parse_preferences(
            {"location": "Bana", "budget": "low"},
            catalog.distinct_locations(),
        )


def test_parse_preferences_notes_too_long(catalog: Catalog) -> None:
    with pytest.raises(PreferenceError, match="500"):
        parse_preferences(
            {
                "location": "Banashankari",
                "budget": "low",
                "notes": "x" * 501,
            },
            catalog.distinct_locations(),
        )


def test_location_exactness_does_not_match_all_bangalore(
    catalog: Catalog, settings: Settings
) -> None:
    prefs = NormalizedPreferences(location="Banashankari", budget="medium")
    results = retrieve_candidates(catalog, prefs, settings=settings)
    names = {r.name for r in results}
    assert "City Wide" not in names
    assert "Onesta" in names or "Mid Meal" in names


def test_listed_in_city_match(settings: Settings) -> None:
    frame = _fixture_frame()
    # Restaurant only listed under Banashankari via listed_in_city
    frame = frame.with_columns(
        pl.when(pl.col("id") == "rest_b")
        .then(pl.lit("Other"))
        .otherwise(pl.col("location"))
        .alias("location"),
        pl.when(pl.col("id") == "rest_b")
        .then(pl.lit("Banashankari"))
        .otherwise(pl.col("listed_in_city"))
        .alias("listed_in_city"),
    )
    catalog = Catalog(frame)
    prefs = NormalizedPreferences(location="Banashankari", budget="medium")
    names = {r.name for r in retrieve_candidates(catalog, prefs, settings=settings)}
    assert "City Wide" in names


def test_cuisine_substring_indian_matches_north_indian(
    catalog: Catalog, settings: Settings
) -> None:
    prefs = NormalizedPreferences(
        location="Indiranagar",
        budget="medium",
        cuisine="Indian",
    )
    results = retrieve_candidates(catalog, prefs, settings=settings)
    assert len(results) == 1
    assert results[0].name == "City Wide"


def test_budget_edges(catalog: Catalog, settings: Settings) -> None:
    def names(budget: str) -> set[str]:
        prefs = NormalizedPreferences(location="Banashankari", budget=budget)  # type: ignore[arg-type]
        return {
            r.name
            for r in retrieve_candidates(catalog, prefs, settings=settings)
        }

    assert "Budget Bites" in names("low")
    assert "Mid Meal" not in names("low")  # 401
    assert "Mid Meal" in names("medium")
    assert "Onesta" in names("medium")  # 600
    assert "High End" not in names("medium")  # 801
    assert "High End" in names("high")
    assert "Budget Bites" not in names("high")


def test_budget_bounds_helper() -> None:
    assert budget_cost_bounds("low", low_max=400, medium_max=800) == (None, 400)
    assert budget_cost_bounds("medium", low_max=400, medium_max=800) == (401, 800)
    assert budget_cost_bounds("high", low_max=400, medium_max=800) == (801, None)


def test_min_rating_excludes_null_when_positive(
    catalog: Catalog, settings: Settings
) -> None:
    prefs = NormalizedPreferences(
        location="Banashankari",
        budget="medium",
        cuisine="Italian",
        min_rating=0,
    )
    with_null = {
        r.name for r in retrieve_candidates(catalog, prefs, settings=settings)
    }
    assert "No Rate Cafe" in with_null

    prefs_floor = prefs.model_copy(update={"min_rating": 4.0})
    without_null = {
        r.name for r in retrieve_candidates(catalog, prefs_floor, settings=settings)
    }
    assert "No Rate Cafe" not in without_null
    assert "Onesta" in without_null


def test_min_rating_exact_boundary(catalog: Catalog, settings: Settings) -> None:
    prefs = NormalizedPreferences(
        location="Banashankari",
        budget="medium",
        min_rating=4.6,
    )
    names = {r.name for r in retrieve_candidates(catalog, prefs, settings=settings)}
    assert names == {"Onesta"}


def test_zero_matches_relax_hint(catalog: Catalog, settings: Settings) -> None:
    prefs = NormalizedPreferences(
        location="Banashankari",
        budget="low",
        cuisine="Italian",
        min_rating=4.9,
    )
    results = retrieve_candidates(catalog, prefs, settings=settings)
    assert results == []
    hint = build_relax_hint(prefs)
    assert "cuisine" in hint
    assert "rating" in hint
    assert "budget" in hint


def test_applied_filters(settings: Settings) -> None:
    prefs = NormalizedPreferences(
        location="Banashankari",
        budget="medium",
        cuisine="Italian",
        min_rating=4.0,
    )
    assert applied_filters(prefs, settings=settings) == {
        "location": "Banashankari",
        "budget": "medium",
        "cuisine": "Italian",
        "min_rating": 4.0,
        "cost_min": 401,
        "cost_max": 800,
    }


def test_catalog_get_and_facets(catalog: Catalog) -> None:
    assert catalog.get("rest_a") is not None
    assert catalog.get("missing") is None
    locs = catalog.distinct_locations()
    assert "Banashankari" in locs
    assert "Indiranagar" in locs
    cuisines = catalog.distinct_cuisines()
    assert "Italian" in cuisines
    assert "North Indian" in cuisines


def test_catalog_from_parquet_missing() -> None:
    with pytest.raises(FileNotFoundError):
        Catalog.from_parquet("data/does-not-exist.parquet")
