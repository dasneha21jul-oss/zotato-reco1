"""Unit tests for Phase 1 cleaning helpers."""

from __future__ import annotations

from zomato_reco.ingest import (
    clean_records,
    deduplicate_records,
    fix_mojibake,
    make_id,
    parse_cost,
    parse_cuisines,
    parse_rating,
    parse_votes,
    parse_yes_no,
    truncate_dish_liked,
)


def test_parse_rating_fraction() -> None:
    assert parse_rating("4.1/5") == 4.1


def test_parse_rating_new_dash_blank() -> None:
    assert parse_rating("NEW") is None
    assert parse_rating("-") is None
    assert parse_rating("") is None
    assert parse_rating(None) is None
    assert parse_rating("  ") is None


def test_parse_rating_bare_and_malformed() -> None:
    assert parse_rating("4.1") == 4.1
    assert parse_rating("not-a-rating") is None


def test_parse_cost_with_commas() -> None:
    assert parse_cost("1,200") == 1200
    assert parse_cost("400") == 400


def test_parse_cost_blank() -> None:
    assert parse_cost("") is None
    assert parse_cost(None) is None
    assert parse_cost("abc") is None


def test_parse_cuisines_split_and_trim() -> None:
    assert parse_cuisines("North Indian, , Chinese") == ["North Indian", "Chinese"]
    assert parse_cuisines(None) == []
    assert parse_cuisines("") == []


def test_parse_yes_no() -> None:
    assert parse_yes_no("Yes") is True
    assert parse_yes_no("yes") is True
    assert parse_yes_no("No") is False
    assert parse_yes_no("Maybe") is False
    assert parse_yes_no(None) is False


def test_parse_votes_default_and_floor() -> None:
    assert parse_votes(None) == 0
    assert parse_votes("12") == 12
    assert parse_votes("-3") == 0


def test_truncate_dish_liked() -> None:
    long = "x" * 200
    assert truncate_dish_liked(long) is not None
    assert len(truncate_dish_liked(long) or "") == 180
    assert truncate_dish_liked("") is None
    assert truncate_dish_liked("Pasta") == "Pasta"


def test_fix_mojibake() -> None:
    assert "é" in fix_mojibake("CafÃ©")


def test_make_id_stable_and_case_insensitive() -> None:
    a = make_id("Onesta", "123 Main St")
    b = make_id(" onesta ", "123 Main St")
    c = make_id("Onesta", "999 Other Rd")
    assert a.startswith("rest_")
    assert a == b
    assert a != c


def test_clean_records_drops_blank_name_keeps_empty_cuisine() -> None:
    rows = [
        {
            "name": "  ",
            "address": "A",
            "location": "Banashankari",
            "listed_in(city)": "Banashankari",
            "listed_in(type)": "Delivery",
            "cuisines": "Italian",
            "rate": "4.0/5",
            "votes": 10,
            "approx_cost(for two people)": "500",
            "rest_type": "Cafe",
            "online_order": "Yes",
            "book_table": "No",
            "dish_liked": "Pizza",
        },
        {
            "name": "Mystery Place",
            "address": "B",
            "location": "Indiranagar",
            "listed_in(city)": "Indiranagar",
            "listed_in(type)": "Dine-out",
            "cuisines": None,
            "rate": "NEW",
            "votes": 0,
            "approx_cost(for two people)": None,
            "rest_type": None,
            "online_order": "No",
            "book_table": "Yes",
            "dish_liked": None,
        },
    ]
    cleaned = clean_records(rows)
    assert len(cleaned) == 1
    assert cleaned[0]["name"] == "Mystery Place"
    assert cleaned[0]["cuisines"] == []
    assert cleaned[0]["rating"] is None
    assert cleaned[0]["cost_for_two"] is None
    assert cleaned[0]["online_order"] is False
    assert cleaned[0]["book_table"] is True


def test_deduplicate_keeps_highest_votes_then_rating() -> None:
    cleaned = clean_records(
        [
            {
                "name": "Dup Cafe",
                "address": "1 Road",
                "location": "Koramangala",
                "listed_in(city)": "Koramangala",
                "listed_in(type)": "Delivery",
                "cuisines": "Cafe",
                "rate": "4.5/5",
                "votes": 10,
                "approx_cost(for two people)": "400",
                "rest_type": "Cafe",
                "online_order": "Yes",
                "book_table": "No",
                "dish_liked": None,
            },
            {
                "name": "Dup Cafe",
                "address": "1 Road",
                "location": "Koramangala",
                "listed_in(city)": "Koramangala",
                "listed_in(type)": "Dine-out",
                "cuisines": "Cafe",
                "rate": "3.0/5",
                "votes": 100,
                "approx_cost(for two people)": "400",
                "rest_type": "Cafe",
                "online_order": "Yes",
                "book_table": "No",
                "dish_liked": None,
            },
            {
                "name": "Dup Cafe",
                "address": "1 Road",
                "location": "Koramangala",
                "listed_in(city)": "Koramangala",
                "listed_in(type)": "Cafes",
                "cuisines": "Cafe",
                "rate": "4.9/5",
                "votes": 100,
                "approx_cost(for two people)": "400",
                "rest_type": "Cafe",
                "online_order": "Yes",
                "book_table": "No",
                "dish_liked": None,
            },
            {
                "name": "Other",
                "address": "2 Road",
                "location": "Indiranagar",
                "listed_in(city)": "Indiranagar",
                "listed_in(type)": "Delivery",
                "cuisines": "Italian",
                "rate": "4.0/5",
                "votes": 5,
                "approx_cost(for two people)": "600",
                "rest_type": "Casual Dining",
                "online_order": "No",
                "book_table": "Yes",
                "dish_liked": "Pasta",
            },
        ]
    )
    deduped = deduplicate_records(cleaned)
    assert len(deduped) == 2
    dup = next(r for r in deduped if r["name"] == "Dup Cafe")
    assert dup["votes"] == 100
    assert dup["rating"] == 4.9
    assert "_dedupe_key" not in dup
