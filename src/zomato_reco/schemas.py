"""Shared request/response and domain schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Budget = Literal["low", "medium", "high"]


class PreferenceRequest(BaseModel):
    """POST /recommendations body."""

    model_config = ConfigDict(extra="ignore")

    location: str
    budget: Budget | None = None
    cuisine: str | None = None
    min_rating: float = Field(default=0.0, ge=0.0, le=5.0)
    notes: str | None = Field(default=None, max_length=500)


class NormalizedPreferences(BaseModel):
    """Validated preferences ready for retrieve/rank. ``budget=None`` means any price."""

    location: str
    budget: Budget | None = None
    cuisine: str | None = None
    min_rating: float = 0.0
    notes: str | None = None


class Restaurant(BaseModel):
    """Cleaned catalog row used across retrieve/rank/API."""

    id: str
    name: str
    address: str = ""
    location: str
    listed_in_city: str = ""
    listed_in_type: str = ""
    cuisines: list[str] = Field(default_factory=list)
    rating: float | None = None
    votes: int = 0
    cost_for_two: int | None = None
    rest_type: str | None = None
    online_order: bool = False
    book_table: bool = False
    dish_liked: str | None = None


class RestaurantCard(BaseModel):
    id: str
    name: str
    cuisines: list[str]
    rating: float | None = None
    votes: int = 0
    cost_for_two: int | None = None
    location: str
    rest_type: str | None = None
    explanation: str | None = None


class RestaurantDetail(BaseModel):
    id: str
    name: str
    address: str = ""
    location: str
    cuisines: list[str]
    rating: float | None = None
    votes: int = 0
    cost_for_two: int | None = None
    rest_type: str | None = None
    online_order: bool = False
    book_table: bool = False
    dishes_liked: list[str] = Field(default_factory=list)


class RecommendationResponse(BaseModel):
    source: Literal["llm", "heuristic"]
    notice: str | None = None
    summary: str | None = None
    applied_filters: dict = Field(default_factory=dict)
    candidate_count: int = 0
    recommendations: list[RestaurantCard] = Field(default_factory=list)
    relax: str | None = None


class HealthResponse(BaseModel):
    status: str
    restaurants: int
    llm_configured: bool


class FacetsResponse(BaseModel):
    city: str = "Bangalore"
    locations: list[str]
    cuisines: list[str]
    budgets: list[Budget]


class PreferenceError(ValueError):
    """Invalid preference payload (maps to HTTP 400 in Phase 3)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
