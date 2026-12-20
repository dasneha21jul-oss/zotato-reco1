"""In-memory restaurant catalog loaded from parquet."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from zomato_reco.config import Settings, get_settings
from zomato_reco.schemas import NormalizedPreferences, Restaurant


def budget_cost_bounds(
    budget: str,
    *,
    low_max: int,
    medium_max: int,
) -> tuple[int | None, int | None]:
    """Return (cost_min, cost_max) inclusive bounds; None means unbounded."""
    if budget == "low":
        return None, low_max
    if budget == "medium":
        return low_max + 1, medium_max
    if budget == "high":
        return medium_max + 1, None
    raise ValueError(f"unknown budget: {budget}")


def _row_to_restaurant(row: dict[str, Any]) -> Restaurant:
    cuisines = row.get("cuisines") or []
    if isinstance(cuisines, str):
        cuisines = [cuisines]
    return Restaurant(
        id=str(row["id"]),
        name=str(row["name"]),
        address=str(row.get("address") or ""),
        location=str(row.get("location") or ""),
        listed_in_city=str(row.get("listed_in_city") or ""),
        listed_in_type=str(row.get("listed_in_type") or ""),
        cuisines=list(cuisines),
        rating=row.get("rating"),
        votes=int(row.get("votes") or 0),
        cost_for_two=row.get("cost_for_two"),
        rest_type=row.get("rest_type"),
        online_order=bool(row.get("online_order")),
        book_table=bool(row.get("book_table")),
        dish_liked=row.get("dish_liked"),
    )


class Catalog:
    """Load parquet at startup; expose filter, get, and facet helpers."""

    def __init__(self, frame: pl.DataFrame) -> None:
        self._frame = frame
        self._by_id: dict[str, Restaurant] = {
            r.id: r for r in (_row_to_restaurant(row) for row in frame.to_dicts())
        }
        self._locations = self._compute_locations(frame)
        self._cuisines = self._compute_cuisines(frame)

    @staticmethod
    def _compute_locations(frame: pl.DataFrame) -> list[str]:
        if frame.height == 0:
            return []
        return (
            pl.concat(
                [
                    frame.select(pl.col("location").alias("loc")),
                    frame.select(pl.col("listed_in_city").alias("loc")),
                ]
            )
            .filter(pl.col("loc").is_not_null() & (pl.col("loc").str.strip_chars() != ""))
            .unique()
            .sort("loc")
            .get_column("loc")
            .to_list()
        )

    @staticmethod
    def _compute_cuisines(frame: pl.DataFrame) -> list[str]:
        if frame.height == 0:
            return []
        return (
            frame.select(pl.col("cuisines").explode().alias("cuisine"))
            .filter(
                pl.col("cuisine").is_not_null()
                & (pl.col("cuisine").str.strip_chars() != "")
            )
            .unique()
            .sort("cuisine")
            .get_column("cuisine")
            .to_list()
        )

    @classmethod
    def from_parquet(cls, path: str | Path) -> Catalog:
        parquet_path = Path(path)
        if not parquet_path.is_file():
            raise FileNotFoundError(f"Catalog parquet not found: {parquet_path}")
        frame = pl.read_parquet(parquet_path)
        return cls(frame)

    @property
    def frame(self) -> pl.DataFrame:
        return self._frame

    def __len__(self) -> int:
        return self._frame.height

    def get(self, restaurant_id: str) -> Restaurant | None:
        return self._by_id.get(restaurant_id)

    def distinct_locations(self) -> list[str]:
        return list(self._locations)

    def distinct_cuisines(self) -> list[str]:
        return list(self._cuisines)

    def filter(
        self,
        preferences: NormalizedPreferences,
        *,
        settings: Settings | None = None,
    ) -> list[Restaurant]:
        """Hard AND filters: location, cuisine, budget, min rating."""
        cfg = settings or get_settings()
        filtered = self._frame

        loc = preferences.location.casefold()
        filtered = filtered.filter(
            (pl.col("location").str.to_lowercase() == loc)
            | (pl.col("listed_in_city").str.to_lowercase() == loc)
        )

        if preferences.cuisine:
            needle = preferences.cuisine.casefold()
            filtered = filtered.filter(
                pl.col("cuisines")
                .list.eval(
                    pl.element().str.to_lowercase().str.contains(needle, literal=True)
                )
                .list.any()
            )

        if preferences.budget is not None:
            cost_min, cost_max = budget_cost_bounds(
                preferences.budget,
                low_max=cfg.budget_low_max,
                medium_max=cfg.budget_medium_max,
            )
            cost = pl.col("cost_for_two")
            cost_expr = cost.is_not_null()
            if cost_min is not None:
                cost_expr = cost_expr & (cost >= cost_min)
            if cost_max is not None:
                cost_expr = cost_expr & (cost <= cost_max)
            filtered = filtered.filter(cost_expr)

        if preferences.min_rating > 0:
            filtered = filtered.filter(
                pl.col("rating").is_not_null()
                & (pl.col("rating") >= preferences.min_rating)
            )

        return [_row_to_restaurant(row) for row in filtered.to_dicts()]
