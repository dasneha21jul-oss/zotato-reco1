"""Phase 4 tests: LLM response parsing and mock HTTP client fallback."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from openai import APIStatusError, APITimeoutError

from zomato_reco.config import Settings
from zomato_reco.llm import (
    HEURISTIC_NOTICE,
    LlmError,
    parse_llm_response,
    rank_with_llm,
    strip_markdown_fence,
)
from zomato_reco.main import create_app
from zomato_reco.prompt import build_messages, candidate_payload
from zomato_reco.schemas import NormalizedPreferences, Restaurant

from fastapi.testclient import TestClient


def _rest(
    rid: str,
    *,
    name: str = "Cafe",
    rating: float | None = 4.5,
    cost: int | None = 500,
    cuisines: list[str] | None = None,
) -> Restaurant:
    return Restaurant(
        id=rid,
        name=name,
        location="Banashankari",
        cuisines=cuisines or ["Italian"],
        rating=rating,
        votes=100,
        cost_for_two=cost,
        rest_type="Cafe",
        online_order=True,
        book_table=False,
        dish_liked="Pasta",
        listed_in_type="Cafes",
    )


@pytest.fixture
def candidates() -> list[Restaurant]:
    return [
        _rest("rest_a", name="Onesta", rating=4.6, cost=600),
        _rest("rest_b", name="Vinny", rating=4.2, cost=800),
        _rest("rest_c", name="Feast", rating=4.0, cost=450),
    ]


@pytest.fixture
def prefs() -> NormalizedPreferences:
    return NormalizedPreferences(
        location="Banashankari",
        budget="medium",
        cuisine="Italian",
        min_rating=4.0,
        notes="family-friendly",
    )


def test_strip_markdown_fence() -> None:
    raw = '```json\n{"summary": "", "recommendations": []}\n```'
    assert strip_markdown_fence(raw).startswith("{")


def test_parse_valid_json(candidates: list[Restaurant]) -> None:
    content = """
    {
      "summary": "Solid Italian picks.",
      "recommendations": [
        {"restaurant_id": "rest_b", "rank": 2, "explanation": "Rated 4.2."},
        {"restaurant_id": "rest_a", "rank": 1, "explanation": "Rated 4.6 with Italian."}
      ]
    }
    """
    result = parse_llm_response(content, candidates)
    assert result.summary == "Solid Italian picks."
    assert [c.id for c in result.recommendations] == ["rest_a", "rest_b"]
    assert result.recommendations[0].name == "Onesta"
    assert result.recommendations[0].rating == 4.6
    assert result.recommendations[0].cost_for_two == 600
    assert "4.6" in (result.recommendations[0].explanation or "")


def test_parse_fenced_markdown(candidates: list[Restaurant]) -> None:
    content = """```json
{"summary": "", "recommendations": [
  {"restaurant_id": "rest_a", "rank": 1, "explanation": "Italian menu."}
]}
```"""
    result = parse_llm_response(content, candidates)
    assert len(result.recommendations) == 1
    assert result.recommendations[0].id == "rest_a"


def test_parse_unknown_id_dropped(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_unknown", "rank": 1, "explanation": "Nope."},
      {"restaurant_id": "rest_a", "rank": 2, "explanation": "Ok."}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert [c.id for c in result.recommendations] == ["rest_a"]


def test_parse_duplicate_ids_keep_first(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_a", "rank": 1, "explanation": "First."},
      {"restaurant_id": "rest_a", "rank": 2, "explanation": "Dup."},
      {"restaurant_id": "rest_b", "rank": 3, "explanation": "Other."}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert [c.id for c in result.recommendations] == ["rest_a", "rest_b"]
    assert result.recommendations[0].explanation == "First."


def test_parse_empty_valid_set_raises(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "ghost", "rank": 1, "explanation": "x"}
    ]}
    """
    with pytest.raises(LlmError, match="no valid"):
        parse_llm_response(content, candidates)


def test_parse_missing_recommendations_raises(candidates: list[Restaurant]) -> None:
    with pytest.raises(LlmError, match="missing recommendations"):
        parse_llm_response('{"summary": "hi"}', candidates)


def test_parse_invalid_json_raises(candidates: list[Restaurant]) -> None:
    with pytest.raises(LlmError, match="invalid JSON"):
        parse_llm_response("not json at all", candidates)


def test_parse_empty_array_raises(candidates: list[Restaurant]) -> None:
    with pytest.raises(LlmError, match="no valid"):
        parse_llm_response(
            '{"summary": "", "recommendations": []}',
            candidates,
        )


def test_parse_more_than_five_capped(candidates: list[Restaurant]) -> None:
    import json

    extra = candidates + [
        _rest("rest_d", name="D"),
        _rest("rest_e", name="E"),
        _rest("rest_f", name="F"),
    ]
    recs = [
        {"restaurant_id": f"rest_{x}", "rank": i, "explanation": "x"}
        for i, x in enumerate(["a", "b", "c", "d", "e", "f"], start=1)
    ]
    payload = json.dumps({"summary": "", "recommendations": recs})
    result = parse_llm_response(payload, extra, result_limit=5)
    assert len(result.recommendations) == 5


def test_parse_order_by_rank_not_array_order(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_c", "rank": 3, "explanation": "third"},
      {"restaurant_id": "rest_a", "rank": 1, "explanation": "first"},
      {"restaurant_id": "rest_b", "rank": 2, "explanation": "second"}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert [c.id for c in result.recommendations] == ["rest_a", "rest_b", "rest_c"]


def test_parse_missing_summary_treated_empty(candidates: list[Restaurant]) -> None:
    content = """
    {"recommendations": [
      {"restaurant_id": "rest_a", "rank": 1, "explanation": "ok"}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert result.summary == ""


def test_parse_empty_explanation_kept(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_a", "rank": 1, "explanation": ""}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert result.recommendations[0].explanation == ""


def test_parse_invented_facts_ignored(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {
        "restaurant_id": "rest_a",
        "rank": 1,
        "explanation": "Rated 9.9 and costs 50.",
        "name": "Fake Name",
        "rating": 9.9,
        "cost_for_two": 50
      }
    ]}
    """
    result = parse_llm_response(content, candidates)
    card = result.recommendations[0]
    assert card.name == "Onesta"
    assert card.rating == 4.6
    assert card.cost_for_two == 600


def test_parse_matching_restaurant_name_kept(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_a", "restaurant_name": " onesta ", "rank": 1,
       "explanation": "Rated 4.6."}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert [c.id for c in result.recommendations] == ["rest_a"]


def test_parse_mismatched_id_remapped_to_named_candidate(
    candidates: list[Restaurant],
) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_c", "restaurant_name": "Onesta", "rank": 1,
       "explanation": "Highest rating (4.6) at 600 for two."},
      {"restaurant_id": "rest_b", "restaurant_name": "Vinny", "rank": 2,
       "explanation": "Rated 4.2."}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert [c.id for c in result.recommendations] == ["rest_a", "rest_b"]
    assert result.recommendations[0].name == "Onesta"
    assert "4.6" in (result.recommendations[0].explanation or "")


def test_parse_unknown_restaurant_name_dropped(candidates: list[Restaurant]) -> None:
    content = """
    {"summary": "", "recommendations": [
      {"restaurant_id": "rest_a", "restaurant_name": "Ghost Diner", "rank": 1,
       "explanation": "Not a candidate."},
      {"restaurant_id": "rest_b", "restaurant_name": "Vinny", "rank": 2,
       "explanation": "Rated 4.2."}
    ]}
    """
    result = parse_llm_response(content, candidates)
    assert [c.id for c in result.recommendations] == ["rest_b"]


def test_build_messages_payload(
    prefs: NormalizedPreferences,
    candidates: list[Restaurant],
) -> None:
    messages = build_messages(prefs, candidates)
    assert messages[0]["role"] == "system"
    assert "JSON" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "Banashankari" in messages[1]["content"]
    payload = candidate_payload(candidates[0])
    assert set(payload) >= {
        "id",
        "name",
        "location",
        "cuisines",
        "rating",
        "votes",
        "cost_for_two",
        "rest_type",
        "online_order",
        "book_table",
        "dish_liked",
        "listed_in_type",
    }


def test_rank_with_llm_mock_success(
    prefs: NormalizedPreferences,
    candidates: list[Restaurant],
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="gsk_test",
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="openai/gpt-oss-120b",
        result_limit=5,
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = MagicMock(
        choices=[
            MagicMock(
                message=MagicMock(
                    content=(
                        '{"summary": "Nice.", "recommendations": ['
                        '{"restaurant_id": "rest_a", "rank": 1, '
                        '"explanation": "Rated 4.6."}]}'
                    )
                )
            )
        ]
    )
    result = rank_with_llm(
        prefs,
        candidates,
        settings=settings,
        client=mock_client,
    )
    assert result.recommendations[0].id == "rest_a"
    assert result.summary == "Nice."
    mock_client.chat.completions.create.assert_called_once()


def test_rank_with_llm_retries_then_raises(
    prefs: NormalizedPreferences,
    candidates: list[Restaurant],
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="gsk_test",
        result_limit=5,
    )
    mock_client = MagicMock()
    err = APIStatusError(
        message="rate limited",
        response=MagicMock(status_code=429, headers={}),
        body={"error": "rate_limited"},
    )
    err.status_code = 429
    mock_client.chat.completions.create.side_effect = [err, err]
    with pytest.raises(LlmError, match="HTTP 429"):
        rank_with_llm(prefs, candidates, settings=settings, client=mock_client)
    assert mock_client.chat.completions.create.call_count == 2


def test_rank_with_llm_timeout_fallback_reason(
    prefs: NormalizedPreferences,
    candidates: list[Restaurant],
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="gsk_test",
        result_limit=5,
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = APITimeoutError(
        request=MagicMock()
    )
    with pytest.raises(LlmError, match="timeout"):
        rank_with_llm(prefs, candidates, settings=settings, client=mock_client)


def test_api_unset_key_heuristic_notice() -> None:
    from zomato_reco.catalog import Catalog
    import polars as pl

    frame = pl.DataFrame(
        {
            "id": ["rest_a"],
            "name": ["Onesta"],
            "address": ["1"],
            "location": ["Banashankari"],
            "listed_in_city": ["Banashankari"],
            "listed_in_type": ["Cafes"],
            "cuisines": [["Italian"]],
            "rating": [4.6],
            "votes": [100],
            "cost_for_two": [600],
            "rest_type": ["Cafe"],
            "online_order": [True],
            "book_table": [False],
            "dish_liked": [None],
        }
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="",
        budget_low_max=400,
        budget_medium_max=800,
        result_limit=5,
    )
    app = create_app(catalog=Catalog(frame), settings=settings)
    with TestClient(app) as client:
        body = client.post(
            "/recommendations",
            json={
                "location": "Banashankari",
                "budget": "medium",
                "cuisine": "Italian",
            },
        ).json()
        assert body["source"] == "heuristic"
        assert body["notice"] == HEURISTIC_NOTICE
        assert body["recommendations"][0]["explanation"] is None


def test_api_invalid_llm_json_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    from zomato_reco.catalog import Catalog
    import polars as pl
    import zomato_reco.main as main_mod

    frame = pl.DataFrame(
        {
            "id": ["rest_a"],
            "name": ["Onesta"],
            "address": ["1"],
            "location": ["Banashankari"],
            "listed_in_city": ["Banashankari"],
            "listed_in_type": ["Cafes"],
            "cuisines": [["Italian"]],
            "rating": [4.6],
            "votes": [100],
            "cost_for_two": [600],
            "rest_type": ["Cafe"],
            "online_order": [True],
            "book_table": [False],
            "dish_liked": [None],
        }
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key="gsk_test",
        budget_low_max=400,
        budget_medium_max=800,
        result_limit=5,
    )

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise LlmError("invalid JSON")

    monkeypatch.setattr(main_mod, "rank_with_llm", boom)
    app = create_app(catalog=Catalog(frame), settings=settings)
    with TestClient(app) as client:
        resp = client.post(
            "/recommendations",
            json={
                "location": "Banashankari",
                "budget": "medium",
                "cuisine": "Italian",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["source"] == "heuristic"
        assert body["notice"] == HEURISTIC_NOTICE
        assert len(body["recommendations"]) == 1
