"""FastAPI application — recommendation API with Groq LLM + heuristic fallback.

Local run (from repo root, after ingest):

    uvicorn zomato_reco.main:app --reload --port 8000

Then open http://127.0.0.1:8000/docs for OpenAPI.

CORS: not enabled. The Streamlit UI calls the API from its Python process
(httpx), not the browser, so dual-port local demo does not need CORS.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from zomato_reco.catalog import Catalog
from zomato_reco.config import Settings, get_settings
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
    """Build the FastAPI app. Pass catalog/settings to skip parquet load (tests)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _configure_logging()
        cfg = settings or get_settings()
        app.state.settings = cfg
        if catalog is not None:
            app.state.catalog = catalog
        else:
            try:
                app.state.catalog = Catalog.from_parquet(cfg.zomato_data_path)
            except FileNotFoundError as exc:
                raise RuntimeError(
                    f"Catalog parquet missing at {cfg.zomato_data_path}. "
                    "Run `python -m zomato_reco.ingest` before starting the API."
                ) from exc
        logger.info(
            "Catalog ready restaurants=%s llm_configured=%s path=%s",
            len(app.state.catalog),
            cfg.llm_configured,
            cfg.zomato_data_path,
        )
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
        cat: Catalog = request.app.state.catalog
        cfg: Settings = request.app.state.settings
        return HealthResponse(
            status="ok",
            restaurants=len(cat),
            llm_configured=cfg.llm_configured,
        )

    @app.get("/catalog/facets", response_model=FacetsResponse)
    def catalog_facets(request: Request) -> FacetsResponse:
        cat: Catalog = request.app.state.catalog
        return FacetsResponse(
            city="Bangalore",
            locations=cat.distinct_locations(),
            cuisines=cat.distinct_cuisines(),
            budgets=["low", "medium", "high"],
        )

    @app.post("/recommendations", response_model=RecommendationResponse)
    def recommendations(
        body: PreferenceRequest,
        request: Request,
    ) -> RecommendationResponse:
        started = time.perf_counter()
        cat: Catalog = request.app.state.catalog
        cfg: Settings = request.app.state.settings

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
