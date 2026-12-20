"""OpenAI-compatible (Groq) LLM client, response parsing, and fallback helpers."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    OpenAI,
)

from zomato_reco.config import Settings, get_settings
from zomato_reco.prompt import build_messages
from zomato_reco.schemas import NormalizedPreferences, Restaurant, RestaurantCard

logger = logging.getLogger(__name__)

HEURISTIC_NOTICE = (
    "Recommendations are ordered by rating and popularity "
    "because the language model was unavailable."
)

_FENCE_RE = re.compile(
    r"^```(?:json)?\s*\n?(.*?)\n?```\s*$",
    re.DOTALL | re.IGNORECASE,
)


class LlmError(Exception):
    """LLM call or parse failed; caller should fall back to heuristic."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class LlmRankResult:
    summary: str
    recommendations: list[RestaurantCard]


def restaurant_to_card(
    restaurant: Restaurant,
    *,
    explanation: str | None = None,
) -> RestaurantCard:
    """Join catalog fields onto a card; never trust model-invented facts."""
    return RestaurantCard(
        id=restaurant.id,
        name=restaurant.name,
        cuisines=list(restaurant.cuisines),
        rating=restaurant.rating,
        votes=restaurant.votes,
        cost_for_two=restaurant.cost_for_two,
        location=restaurant.location,
        rest_type=restaurant.rest_type,
        explanation=explanation,
    )


def strip_markdown_fence(text: str) -> str:
    """Strip one optional markdown code fence around JSON."""
    stripped = text.strip()
    match = _FENCE_RE.match(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def _rank_key(raw: Any) -> tuple[int, float]:
    """Sort key: valid ranks ascending; missing/non-numeric last."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return (1, 0.0)
    return (0, value)


def _normalize_name(name: str) -> str:
    return " ".join(name.casefold().split())


def _resolve_restaurant_id(
    rid: str,
    claimed_name: Any,
    by_id: dict[str, Restaurant],
    ids_by_name: dict[str, list[str]],
) -> str | None:
    """Return the candidate id the entry describes, or None to drop it.

    The model sometimes pairs one candidate's explanation with another's id;
    the echoed name decides which restaurant the explanation belongs to.
    """
    if claimed_name is None or not str(claimed_name).strip():
        return rid if rid in by_id else None
    matches = ids_by_name.get(_normalize_name(str(claimed_name)), [])
    if rid in matches:
        return rid
    if len(matches) == 1:
        return matches[0]
    return None


def parse_llm_response(
    content: str,
    candidates: list[Restaurant],
    *,
    result_limit: int = 5,
) -> LlmRankResult:
    """Parse model JSON, drop unknown ids, dedupe, join catalog fields.

    Raises LlmError when JSON is invalid or fewer than one valid id remains.
    """
    if not content or not str(content).strip():
        raise LlmError("empty model content")

    text = strip_markdown_fence(str(content))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LlmError(f"invalid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise LlmError("model JSON root must be an object")

    if "recommendations" not in payload:
        raise LlmError("missing recommendations")

    raw_recs = payload.get("recommendations")
    if not isinstance(raw_recs, list):
        raise LlmError("recommendations must be an array")

    by_id = {r.id: r for r in candidates}
    ids_by_name: dict[str, list[str]] = {}
    for r in candidates:
        ids_by_name.setdefault(_normalize_name(r.name), []).append(r.id)
    items: list[tuple[Any, str, str]] = []
    for entry in raw_recs:
        if not isinstance(entry, dict):
            continue
        rid = entry.get("restaurant_id")
        if rid is None:
            continue
        rid_str = _resolve_restaurant_id(
            str(rid), entry.get("restaurant_name"), by_id, ids_by_name
        )
        if rid_str is None:
            if str(rid) in by_id:
                logger.warning(
                    "Dropped LLM entry: restaurant_name %r does not match id %s",
                    entry.get("restaurant_name"),
                    rid,
                )
            continue
        explanation = entry.get("explanation", "")
        if explanation is None:
            explanation = ""
        else:
            explanation = str(explanation)
        items.append((entry.get("rank"), rid_str, explanation))

    items.sort(key=lambda t: _rank_key(t[0]))

    seen: set[str] = set()
    ordered: list[tuple[str, str]] = []
    for _rank, rid, explanation in items:
        if rid in seen:
            continue
        seen.add(rid)
        ordered.append((rid, explanation))
        if len(ordered) >= result_limit:
            break

    if not ordered:
        raise LlmError("no valid restaurant ids")

    summary_raw = payload.get("summary", "")
    summary = "" if summary_raw is None else str(summary_raw)

    # Empty explanation kept as "" — never invent prose.
    cards = [
        restaurant_to_card(by_id[rid], explanation=explanation)
        for rid, explanation in ordered
    ]
    return LlmRankResult(summary=summary, recommendations=cards)


def _supports_json_object_mode(model: str) -> bool:
    """gpt-oss reasoning models often fail Groq json_object validation; parse content instead."""
    return "gpt-oss" not in model.casefold()


def _chat_completion(
    client: OpenAI,
    *,
    model: str,
    messages: list[dict[str, str]],
    use_json_object: bool,
) -> str:
    # Budget above ~800 visible tokens so reasoning models (gpt-oss) still finish JSON.
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 2500,
    }
    if use_json_object:
        kwargs["response_format"] = {"type": "json_object"}
    response = client.chat.completions.create(**kwargs)
    message = response.choices[0].message
    content = message.content or ""
    if not content.strip():
        finish = getattr(response.choices[0], "finish_reason", None)
        raise LlmError(f"empty model content (finish_reason={finish})")
    return content


def _should_retry(exc: BaseException) -> bool:
    if isinstance(exc, APITimeoutError | APIConnectionError):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


def _call_groq(
    messages: list[dict[str, str]],
    settings: Settings,
    *,
    client: OpenAI | None = None,
) -> str:
    """Chat completions with one retry on 429/5xx/timeout/connection errors."""
    http_client = client or OpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        timeout=30.0,
    )
    last_error: BaseException | None = None
    use_json_object = _supports_json_object_mode(settings.llm_model)
    for attempt in range(2):
        try:
            return _chat_completion(
                http_client,
                model=settings.llm_model,
                messages=messages,
                use_json_object=use_json_object,
            )
        except LlmError:
            raise
        except Exception as exc:  # noqa: BLE001 — mapped to LlmError
            last_error = exc
            status = getattr(exc, "status_code", None)
            body = getattr(exc, "body", None)
            logger.warning(
                "LLM call failed attempt=%s status=%s reason=%s body=%s",
                attempt + 1,
                status,
                type(exc).__name__,
                str(body)[:200] if body is not None else "",
            )
            # Some models/providers reject response_format; retry without it once.
            if (
                use_json_object
                and isinstance(exc, APIStatusError)
                and exc.status_code == 400
            ):
                use_json_object = False
                continue
            if attempt == 0 and _should_retry(exc):
                continue
            break

    assert last_error is not None
    if isinstance(last_error, APITimeoutError):
        raise LlmError("timeout") from last_error
    if isinstance(last_error, APIConnectionError):
        raise LlmError("connection error") from last_error
    if isinstance(last_error, APIStatusError):
        raise LlmError(f"HTTP {last_error.status_code}") from last_error
    raise LlmError(type(last_error).__name__) from last_error


def rank_with_llm(
    preferences: NormalizedPreferences,
    candidates: list[Restaurant],
    *,
    settings: Settings | None = None,
    client: OpenAI | None = None,
) -> LlmRankResult:
    """Call the model, parse JSON, join catalog ids. Caller handles fallback."""
    cfg = settings or get_settings()
    if not candidates:
        raise LlmError("no candidates")
    if not cfg.llm_configured:
        raise LlmError("llm not configured")

    messages = build_messages(preferences, candidates)
    content = _call_groq(messages, cfg, client=client)
    return parse_llm_response(
        content,
        candidates,
        result_limit=cfg.result_limit,
    )
