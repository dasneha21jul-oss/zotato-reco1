"""FastAPI application — recommendation API with Groq LLM + heuristic fallback.

Local run (from repo root, after ingest):

    uvicorn zomato_reco.main:app --reload --port 8000

Then open http://127.0.0.1:8000/docs for OpenAPI.

CORS: not enabled. The Streamlit UI calls the API from its Python process
(httpx), not the browser, so dual-port local demo does not need CORS.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from zomato_reco.catalog import Catalog
from zomato_reco.config import Settings, get_settings
from zomato_reco.ingest import DISH_LIKED_MAX
from zomato_reco.llm import HEURISTIC_NOTICE, LlmError, rank_with_llm, restaurant_to_card
from zomato_reco.preferences import parse_preferences
from zomato_reco.rank import heuristic_rank
from zomato_reco.retrieve import applied_filters, build_relax_hint, retrieve_candidates
from zomato_reco.schemas import (
    FacetsResponse,
    HealthResponse,
    PreferenceError,
    PreferenceRequest,
    RecommendationResponse,
    RestaurantDetail,
)

logger = logging.getLogger(__name__)


def _configure_logging() -> None:
    """Plain request/ingest-friendly logging if the host has not configured it."""
    root = logging.getLogger()
    if root.handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _heuristic_response(
    *,
    shortlist_top: list,
    filters: dict,
    candidate_count: int,
    notice: str | None,
) -> RecommendationResponse:
    return RecommendationResponse(
        source="heuristic",
        notice=notice,
        summary=None,
        applied_filters=filters,
        candidate_count=candidate_count,
        recommendations=[restaurant_to_card(r) for r in shortlist_top],
        relax=None,
    )


def create_app(
    *,
    catalog: Catalog | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    """Build the FastAPI app. Pass catalog/settings to skip parquet load (tests).

    The catalog loads in ``lifespan`` and, if that hook never ran (some serverless
    runtimes skip it), on first request via ``_state``.
    """

    load_lock = threading.Lock()

    def _ensure_state(app: FastAPI) -> tuple[Catalog, Settings]:
        state = app.state
        if getattr(state, "catalog", None) is not None:
            return state.catalog, state.settings
        with load_lock:
            if getattr(state, "catalog", None) is None:
                _configure_logging()
                cfg = settings or get_settings()
                if catalog is not None:
                    loaded = catalog
                else:
                    try:
                        loaded = Catalog.from_parquet(cfg.zomato_data_path)
                    except FileNotFoundError as exc:
                        raise RuntimeError(
                            f"Catalog parquet missing at {cfg.zomato_data_path}. "
                            "Run `python -m zomato_reco.ingest` before starting the API."
                        ) from exc
                state.settings = cfg
                state.catalog = loaded
                logger.info(
                    "Catalog ready restaurants=%s llm_configured=%s path=%s",
                    len(loaded),
                    cfg.llm_configured,
                    cfg.zomato_data_path,
                )
        return state.catalog, state.settings

    def _state(request: Request) -> tuple[Catalog, Settings]:
        return _ensure_state(request.app)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _ensure_state(app)
        yield

    app = FastAPI(
        title="Zomato Reco",
        description=(
            "Bangalore restaurant recommendations with Groq ranking when configured. "
            "Falls back to heuristic order if the LLM is unavailable. "
            "Run: `uvicorn zomato_reco.main:app --reload --port 8000`."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.exception_handler(PreferenceError)
    async def preference_error_handler(
        _request: Request,
        exc: PreferenceError,
    ) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": exc.message})

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        parts: list[str] = []
        for err in exc.errors():
            loc = [str(x) for x in err.get("loc", ()) if x != "body"]
            label = ".".join(loc)
            msg = err.get("msg", "invalid value")
            parts.append(f"{label}: {msg}" if label else msg)
        detail = "; ".join(parts) if parts else "Invalid request"
        return JSONResponse(status_code=400, content={"detail": detail})

    @app.get("/health", response_model=HealthResponse)
    def health(request: Request) -> HealthResponse:
        cat, cfg = _state(request)
        return HealthResponse(
            status="ok",
            restaurants=len(cat),
            llm_configured=cfg.llm_configured,
        )

    @app.get("/catalog/facets", response_model=FacetsResponse)
    def catalog_facets(request: Request) -> FacetsResponse:
        cat, _cfg = _state(request)
        return FacetsResponse(
            city="Bangalore",
            locations=cat.distinct_locations(),
            cuisines=cat.distinct_cuisines(),
            budgets=["low", "medium", "high"],
        )

    @app.get("/restaurants/{restaurant_id}", response_model=RestaurantDetail)
    def restaurant_detail(restaurant_id: str, request: Request) -> RestaurantDetail:
        cat, _cfg = _state(request)
        restaurant = cat.get(restaurant_id)
        if restaurant is None:
            raise HTTPException(status_code=404, detail="Restaurant not found")
        raw_dishes = restaurant.dish_liked or ""
        dishes = [d.strip() for d in raw_dishes.split(",") if d.strip()]
        if len(raw_dishes) >= DISH_LIKED_MAX and len(dishes) > 1:
            dishes.pop()
        return RestaurantDetail(
            id=restaurant.id,
            name=restaurant.name,
            address=restaurant.address,
            location=restaurant.location,
            cuisines=list(restaurant.cuisines),
            rating=restaurant.rating,
            votes=restaurant.votes,
            cost_for_two=restaurant.cost_for_two,
            rest_type=restaurant.rest_type,
            online_order=restaurant.online_order,
            book_table=restaurant.book_table,
            dishes_liked=dishes,
        )

    @app.post("/recommendations", response_model=RecommendationResponse)
    def recommendations(
        body: PreferenceRequest,
        request: Request,
    ) -> RecommendationResponse:
        started = time.perf_counter()
        cat, cfg = _state(request)

        try:
            prefs = parse_preferences(
                body.model_dump(),
                cat.distinct_locations(),
            )
        except PreferenceError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc

        survivors = retrieve_candidates(cat, prefs, settings=cfg)
        filters = applied_filters(prefs, settings=cfg)

        def _log(source: str, candidate_count: int) -> None:
            latency_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "recommendations filters=%s candidate_count=%s source=%s latency_ms=%.1f",
                filters,
                candidate_count,
                source,
                latency_ms,
            )

        if not survivors:
            _log("heuristic", 0)
            return RecommendationResponse(
                source="heuristic",
                notice=None,
                summary=None,
                applied_filters=filters,
                candidate_count=0,
                recommendations=[],
                relax=build_relax_hint(prefs),
            )

        shortlist = heuristic_rank(
            survivors,
            prefs,
            limit=cfg.candidate_limit,
        )
        heuristic_top = shortlist[: cfg.result_limit]
        candidate_count = len(survivors)

        if not cfg.llm_configured:
            _log("heuristic", candidate_count)
            return _heuristic_response(
                shortlist_top=heuristic_top,
                filters=filters,
                candidate_count=candidate_count,
                notice=HEURISTIC_NOTICE,
            )

        try:
            llm_result = rank_with_llm(prefs, shortlist, settings=cfg)
        except LlmError as exc:
            # Reason only — never log API keys or full prompts.
            logger.warning("LLM unavailable; using heuristic fallback: %s", exc.reason)
            _log("heuristic", candidate_count)
            return _heuristic_response(
                shortlist_top=heuristic_top,
                filters=filters,
                candidate_count=candidate_count,
                notice=HEURISTIC_NOTICE,
            )

        _log("llm", candidate_count)
        return RecommendationResponse(
            source="llm",
            notice=None,
            summary=llm_result.summary or None,
            applied_filters=filters,
            candidate_count=candidate_count,
            recommendations=llm_result.recommendations,
            relax=None,
        )

    return app


app = create_app()
