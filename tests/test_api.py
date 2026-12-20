"""Phase 3 tests: FastAPI health, facets, and heuristic recommendations."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient

from zomato_reco.catalog import Catalog
from zomato_reco.config import Settings
from zomato_reco.main import create_app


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
                "Bangalore",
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
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="",
        budget_low_max=400,
        budget_medium_max=800,
        candidate_limit=15,
        result_limit=5,
    )


@pytest.fixture
def catalog() -> Catalog:
    return Catalog(_fixture_frame())


@pytest.fixture
def client(catalog: Catalog, settings: Settings) -> TestClient:
    app = create_app(catalog=catalog, settings=settings)
    with TestClient(app) as test_client:
        yield test_client


def test_health_llm_unset(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["restaurants"] == 6
    assert body["llm_configured"] is False


def test_health_llm_configured(catalog: Catalog) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="gsk_test",
        budget_low_max=400,
        budget_medium_max=800,
    )
    app = create_app(catalog=catalog, settings=settings)
    with TestClient(app) as test_client:
        body = test_client.get("/health").json()
        assert body["llm_configured"] is True


def test_facets(client: TestClient) -> None:
    resp = client.get("/catalog/facets")
    assert resp.status_code == 200
    body = resp.json()
    assert body["city"] == "Bangalore"
    assert body["budgets"] == ["low", "medium", "high"]
    assert "Banashankari" in body["locations"]
    assert "Italian" in body["cuisines"]
    assert body["locations"] == sorted(body["locations"])
    assert body["cuisines"] == sorted(body["cuisines"])


def test_recommendations_heuristic_matches(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={
            "location": "Banashankari",
            "budget": "medium",
            "cuisine": "Italian",
            "min_rating": 4.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "heuristic"
    assert body["summary"] is None
    assert body["notice"] is not None  # LLM unset → heuristic notice (Phase 4)
    assert body["relax"] is None
    assert body["candidate_count"] >= 1
    assert 1 <= len(body["recommendations"]) <= 5
    assert body["applied_filters"]["cost_min"] == 401
    assert body["applied_filters"]["cost_max"] == 800
    for card in body["recommendations"]:
        assert card["explanation"] is None
        assert "Italian" in " ".join(card["cuisines"]) or any(
            "italian" in c.casefold() for c in card["cuisines"]
        )
        assert card["rating"] is not None and card["rating"] >= 4.0
        assert 401 <= card["cost_for_two"] <= 800


def test_recommendations_min_rating_filters_out(client: TestClient) -> None:
    loose = client.post(
        "/recommendations",
        json={
            "location": "Banashankari",
            "budget": "medium",
            "cuisine": "Italian",
            "min_rating": 4.0,
        },
    ).json()
    tight = client.post(
        "/recommendations",
        json={
            "location": "Banashankari",
            "budget": "medium",
            "cuisine": "Italian",
            "min_rating": 4.7,
        },
    ).json()
    loose_ids = {c["id"] for c in loose["recommendations"]}
    tight_ids = {c["id"] for c in tight["recommendations"]}
    # Onesta (4.6) matches loose but not tight; High End is high budget.
    assert "rest_a" in loose_ids
    assert "rest_a" not in tight_ids


def test_recommendations_zero_matches_relax(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={
            "location": "Banashankari",
            "budget": "low",
            "cuisine": "Italian",
            "min_rating": 4.5,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["recommendations"] == []
    assert body["candidate_count"] == 0
    assert body["source"] == "heuristic"
    assert body["relax"] is not None
    assert "Banashankari" in body["relax"]
    assert "cuisine" in body["relax"].casefold() or "Italian" in body["relax"]


def test_unknown_location_400(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={"location": "Mumbai", "budget": "medium"},
    )
    assert resp.status_code == 400
    assert "Bangalore" in resp.json()["detail"]


def test_missing_required_400(client: TestClient) -> None:
    resp = client.post("/recommendations", json={"budget": "medium"})
    assert resp.status_code == 400


def test_min_rating_out_of_range_400(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={"location": "Banashankari", "budget": "medium", "min_rating": 9},
    )
    assert resp.status_code == 400


def test_notes_too_long_400(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={
            "location": "Banashankari",
            "budget": "medium",
            "notes": "x" * 501,
        },
    )
    assert resp.status_code == 400


def test_extra_fields_ignored(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={
            "location": "Banashankari",
            "budget": "medium",
            "cuisine": "Italian",
            "extra_field": "ignored",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["source"] == "heuristic"


def test_result_limit_caps_body(client: TestClient, settings: Settings) -> None:
    resp = client.post(
        "/recommendations",
        json={"location": "Banashankari", "budget": "medium"},
    )
    body = resp.json()
    assert body["candidate_count"] >= len(body["recommendations"])
    assert len(body["recommendations"]) <= settings.result_limit


def test_applied_filters_high_budget_cost_max_null(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={"location": "Banashankari", "budget": "high", "cuisine": "Italian"},
    )
    assert resp.status_code == 200
    filters = resp.json()["applied_filters"]
    assert filters["cost_min"] == 801
    assert filters["cost_max"] is None


def test_budget_omitted_matches_all_prices(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={"location": "Banashankari", "cuisine": "Italian"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["applied_filters"]["budget"] is None
    assert body["applied_filters"]["cost_min"] is None
    assert body["applied_filters"]["cost_max"] is None
    names = {r["name"] for r in body["recommendations"]}
    assert {"Onesta", "Mid Meal", "High End"} <= names


def test_invalid_budget_400(client: TestClient) -> None:
    resp = client.post(
        "/recommendations",
        json={"location": "Banashankari", "budget": "cheap"},
    )
    assert resp.status_code == 400


def test_restaurant_detail(client: TestClient) -> None:
    resp = client.get("/restaurants/rest_a")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Onesta"
    assert body["address"] == "1"
    assert body["cuisines"] == ["Pizza", "Cafe", "Italian"]
    assert body["dishes_liked"] == []


def test_restaurant_detail_404(client: TestClient) -> None:
    resp = client.get("/restaurants/missing")
    assert resp.status_code == 404


def test_missing_parquet_fails_startup(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        zomato_data_path=tmp_path / "missing.parquet",
        llm_api_key="",
    )
    app = create_app(settings=settings)
    with pytest.raises(RuntimeError, match="Catalog parquet missing"):
        with TestClient(app):
            pass


@pytest.mark.skipif(
    not Path("data/restaurants.parquet").is_file(),
    reason="cleaned parquet not present",
)
def test_live_parquet_banashankari_italian() -> None:
    """Exit-criteria smoke against the real catalog when available."""
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        zomato_data_path=Path("data/restaurants.parquet"),
        llm_api_key="",
        budget_low_max=400,
        budget_medium_max=800,
        result_limit=5,
    )
    catalog = Catalog.from_parquet(settings.zomato_data_path)
    app = create_app(catalog=catalog, settings=settings)
    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["restaurants"] > 0
        assert health["llm_configured"] is False

        resp = client.post(
            "/recommendations",
            json={
                "location": "Banashankari",
                "budget": "medium",
                "cuisine": "Italian",
                "min_rating": 4.0,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["source"] == "heuristic"
        for card in body["recommendations"]:
            assert card["explanation"] is None
            assert card["rating"] is not None and card["rating"] >= 4.0
