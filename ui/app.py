"""Streamlit UI — HTTP client only. Does not import catalog/retriever.

Run (API must already be up on API_BASE_URL):

    streamlit run ui/app.py
"""

from __future__ import annotations

import html
import os
from typing import Any

import httpx
import streamlit as st

DEFAULT_API_BASE = "http://127.0.0.1:8000"
ANY_CUISINE = "Any"
BUDGETS = ("low", "medium", "high")
BUDGET_LABELS = {
    "low": "Low · up to ₹400",
    "medium": "Medium · ₹401–800",
    "high": "High · ₹801+",
}
QUICK_CUISINES = (
    "North Indian",
    "South Indian",
    "Chinese",
    "Italian",
    "Biryani",
    "Cafe",
    "Continental",
    "Andhra",
)
NOTES_MAX = 500
DEFAULT_MIN_RATING = 4.0


def api_base_url() -> str:
    """Resolve API URL from env or Streamlit secrets."""
    env = os.getenv("API_BASE_URL", "").strip()
    if env:
        return env.rstrip("/")
    try:
        secret = st.secrets.get("API_BASE_URL", "")  # type: ignore[attr-defined]
        if secret:
            return str(secret).strip().rstrip("/")
    except Exception:
        pass
    return DEFAULT_API_BASE


def fetch_facets(base: str) -> dict[str, Any]:
    with httpx.Client(base_url=base, timeout=15.0) as client:
        resp = client.get("/catalog/facets")
        resp.raise_for_status()
        return resp.json()


def fetch_health(base: str) -> dict[str, Any] | None:
    """Best-effort header stats; the page still works without them."""
    try:
        with httpx.Client(base_url=base, timeout=5.0) as client:
            resp = client.get("/health")
            resp.raise_for_status()
            return resp.json()
    except Exception:  # noqa: BLE001
        return None


def post_recommendations(base: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any] | str]:
    with httpx.Client(base_url=base, timeout=60.0) as client:
        resp = client.post("/recommendations", json=payload)
        try:
            body: dict[str, Any] | str = resp.json()
        except Exception:
            body = resp.text
        return resp.status_code, body


def _fmt_rating(value: Any) -> str:
    if value is None:
        return "N/A"
    return f"{float(value):.1f}"


def _fmt_cost(value: Any) -> str:
    if value is None:
        return "N/A"
    return f"₹{int(value):,}"


def _icon(name: str, cls: str = "") -> str:
    return f'<span class="msym {cls}" aria-hidden="true">{name}</span>'


def _inject_styles() -> None:
    st.markdown(
        """
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@600;700;800&family=Inter:wght@400;500;600&display=swap');
@import url('https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&display=block');

:root {
  --primary: #E23744;
  --secondary: #F5B83D;
  --success: #22C55E;
  --ai-purple: #A855F7;
  --surface: #0F0F12;
  --surface-container: #1A1A1F;
  --surface-elevated: #24242B;
  --on-surface: #F5F5F7;
  --on-surface-variant: #A1A1AA;
  --outline: #2E2E36;
}

html, body, .stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button {
  font-family: "Inter", sans-serif;
}
h1, h2, h3, .zr-display {
  font-family: "Plus Jakarta Sans", sans-serif !important;
}
.msym {
  font-family: "Material Symbols Outlined";
  font-weight: normal;
  font-style: normal;
  display: inline-block;
  line-height: 1;
  white-space: nowrap;
  direction: ltr;
  vertical-align: middle;
  -webkit-font-smoothing: antialiased;
}
.msym.fill { font-variation-settings: 'FILL' 1; }

.stApp { background: var(--surface); }
[data-testid="stHeader"] { display: none; }
[data-testid="stMainBlockContainer"], .block-container {
  max-width: 728px;
  padding-top: 7rem;
  padding-bottom: 4rem;
}

/* Top navigation */
.zr-nav {
  position: fixed;
  top: 0; left: 0; right: 0;
  z-index: 999;
  height: 64px;
  background: rgba(15, 15, 18, 0.95);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--outline);
}
.zr-nav-inner {
  max-width: 1100px;
  height: 100%;
  margin: 0 auto;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.zr-brand { display: flex; align-items: center; gap: 12px; }
.zr-logo {
  width: 36px; height: 36px;
  border-radius: 12px;
  background: var(--primary);
  color: #0D0D0D;
  display: flex; align-items: center; justify-content: center;
  font-size: 20px;
}
.zr-brand-name {
  font-family: "Plus Jakarta Sans", sans-serif;
  font-size: 18px; font-weight: 600; letter-spacing: -0.1px;
  color: var(--on-surface);
}
.zr-brand .msym.spark { color: var(--primary); font-size: 14px; margin-left: 4px; }
.zr-nav-stats { display: flex; align-items: center; gap: 16px; }
.zr-count {
  font-size: 13px; font-weight: 500;
  color: var(--on-surface-variant);
  font-variant-numeric: tabular-nums;
}
.zr-ai-pill {
  display: inline-flex; align-items: center; gap: 8px;
  padding: 4px 12px;
  border-radius: 9999px;
  background: var(--surface-container);
  border: 1px solid var(--outline);
  font-size: 12px; font-weight: 500;
  color: var(--on-surface);
}
.zr-dot { width: 8px; height: 8px; border-radius: 9999px; background: var(--success); }
.zr-dot.off { background: var(--secondary); }

/* Hero */
.zr-hero { text-align: center; margin-bottom: 32px; }
.zr-hero h1 {
  font-size: 44px; line-height: 52px; font-weight: 800; letter-spacing: -0.75px;
  color: var(--on-surface);
  margin: 0 0 12px 0;
  padding: 0;
  text-wrap: balance;
}
.zr-hero p {
  font-size: 16px; line-height: 24px;
  color: var(--on-surface-variant);
  margin: 0 auto;
  max-width: 60ch;
}
@media (max-width: 640px) {
  .zr-hero h1 { font-size: 30px; line-height: 36px; letter-spacing: -0.5px; }
}

/* Preference card */
.st-key-pref_card {
  background: rgba(26, 26, 31, 0.9);
  border: 1px solid var(--outline);
  border-radius: 16px;
  padding: 32px;
  box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.6);
  gap: 24px;
}
@media (max-width: 640px) {
  .st-key-pref_card { padding: 20px; }
}
.st-key-pref_card label p,
.st-key-pref_card [data-testid="stWidgetLabel"] p {
  font-size: 13px; font-weight: 500; letter-spacing: 0.1px;
  color: var(--on-surface);
}
.st-key-pref_card [data-baseweb="select"] > div,
.st-key-pref_card textarea {
  background: var(--surface-elevated);
  border-color: var(--outline);
  font-size: 16px;
}
.st-key-pref_card [data-baseweb="select"] > div:focus-within,
.st-key-pref_card [data-baseweb="textarea"]:focus-within {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px rgba(226, 55, 68, 0.4);
}
.st-key-pref_location [data-testid="stWidgetLabel"] p::after,
.st-key-pref_budget [data-testid="stWidgetLabel"] p::after {
  content: " *";
  color: var(--primary);
}
.zr-hero [data-testid="stHeaderActionElements"] { display: none; }

/* Budget segmented control */
.st-key-pref_budget [role="radiogroup"] {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  background: var(--surface-elevated);
  border: 1px solid var(--outline);
  border-radius: 12px;
  padding: 4px;
}
.st-key-pref_budget [role="radiogroup"] button {
  width: 100%;
  border: none;
  border-radius: 8px;
  padding-top: 12px; padding-bottom: 12px;
  background: transparent;
  color: var(--on-surface-variant);
  transition: background-color 150ms cubic-bezier(0.2, 0, 0, 1), color 150ms cubic-bezier(0.2, 0, 0, 1);
}
.st-key-pref_budget [role="radiogroup"] button p { color: inherit; font-size: 13px; font-weight: 500; }
.st-key-pref_budget [role="radiogroup"] button:hover { color: var(--on-surface); }
.st-key-pref_budget [role="radiogroup"] button[aria-checked="true"] {
  background: var(--primary);
  color: #0D0D0D;
}
.st-key-pref_budget [role="radiogroup"] button[aria-checked="true"] p { font-weight: 600; }

/* Quick cuisine pills */
.st-key-quick_cuisine button {
  background: var(--surface-elevated);
  border: 1px solid var(--outline);
  color: var(--on-surface-variant);
}
.st-key-quick_cuisine button p { color: inherit; font-size: 12px; font-weight: 500; }
.st-key-quick_cuisine button:hover { border-color: rgba(226, 55, 68, 0.5); color: var(--on-surface); }
.st-key-quick_cuisine button[aria-checked="true"],
.st-key-quick_cuisine button[data-selected="true"] {
  background: rgba(226, 55, 68, 0.15);
  border-color: var(--primary);
  color: var(--on-surface);
}

/* Rating */
.zr-row { display: flex; align-items: center; justify-content: space-between; }
.zr-label { font-size: 13px; font-weight: 500; color: var(--on-surface); }
.zr-badge {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 4px 12px;
  border-radius: 9999px;
  background: var(--surface-elevated);
  border: 1px solid var(--outline);
  font-size: 13px; font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--on-surface);
}
.zr-badge .msym, .zr-stars .msym.fill { color: var(--secondary); }
.zr-badge .msym { font-size: 16px; }
.zr-scale {
  display: flex; align-items: center; justify-content: space-between;
  font-size: 12px; color: var(--on-surface-variant);
  font-variant-numeric: tabular-nums;
  margin-top: -8px;
}
.zr-stars .msym { font-size: 14px; color: var(--on-surface-variant); }
.st-key-pref_min_rating [data-testid="stSliderThumbValue"] { display: none; }
.st-key-pref_min_rating [data-testid="stSliderTickBarMin"],
.st-key-pref_min_rating [data-testid="stSliderTickBarMax"] { display: none; }

/* Inline field error */
.zr-field-error {
  display: flex; align-items: center; gap: 4px;
  font-size: 12px; color: #F87171;
  margin-top: -8px;
}
.zr-field-error .msym { font-size: 14px; }

/* Submit */
.st-key-get_recommendations button {
  padding-top: 16px; padding-bottom: 16px;
  font-size: 15px; font-weight: 600;
  color: #0D0D0D;
}
.st-key-get_recommendations button p { font-size: 15px; font-weight: 600; color: #0D0D0D; }
.st-key-get_recommendations button:hover { opacity: 0.95; }

/* Results */
.zr-results-head { margin: 48px 0 16px 0; }
.zr-results-head h2 {
  font-size: 22px; line-height: 28px; font-weight: 700; letter-spacing: -0.2px;
  color: var(--on-surface);
  margin: 0 0 4px 0; padding: 0;
}
.zr-results-meta { font-size: 13px; color: var(--on-surface-variant); }
.zr-summary {
  display: flex; gap: 12px; align-items: flex-start;
  background: var(--surface-container);
  border: 1px solid var(--outline);
  border-left: 3px solid var(--ai-purple);
  border-radius: 12px;
  padding: 12px 16px;
  margin-bottom: 16px;
  color: var(--on-surface);
  font-size: 14px; line-height: 20px;
}
.zr-summary .msym { color: var(--ai-purple); font-size: 18px; }
.zr-notice {
  display: flex; gap: 8px; align-items: center;
  background: #33250A;
  border: 1px solid rgba(245, 184, 61, 0.3);
  color: #FFDEA8;
  border-radius: 12px;
  padding: 12px 16px;
  margin-bottom: 16px;
  font-size: 14px;
}
.zr-notice .msym { color: var(--secondary); font-size: 18px; }
.zr-card {
  display: flex; gap: 16px;
  background: var(--surface-container);
  border: 1px solid var(--outline);
  border-radius: 16px;
  padding: 20px;
  margin-bottom: 12px;
  transition: transform 200ms cubic-bezier(0.2, 0, 0, 1), border-color 200ms cubic-bezier(0.2, 0, 0, 1);
}
.zr-card:hover { transform: translateY(-2px); border-color: rgba(226, 55, 68, 0.5); }
.zr-rank {
  flex-shrink: 0;
  width: 36px; height: 36px;
  border-radius: 12px;
  background: #381217;
  color: #FFDAD8;
  display: flex; align-items: center; justify-content: center;
  font-family: "Plus Jakarta Sans", sans-serif;
  font-weight: 700; font-size: 16px;
}
.zr-card-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.zr-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.zr-card-head h3 {
  font-size: 18px; line-height: 24px; font-weight: 600; letter-spacing: -0.1px;
  color: var(--on-surface);
  margin: 0; padding: 0;
}
.zr-rating {
  flex-shrink: 0;
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 8px;
  border-radius: 8px;
  background: #0D2918;
  color: #86EFAC;
  font-size: 13px; font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.zr-rating .msym { font-size: 14px; }
.zr-card-meta {
  display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px;
  font-size: 13px; color: var(--on-surface-variant);
}
.zr-card-meta .msym { font-size: 16px; margin-right: 2px; }
.zr-chips { display: flex; flex-wrap: wrap; gap: 8px; }
.zr-chip {
  padding: 2px 10px;
  border-radius: 9999px;
  background: var(--surface-elevated);
  border: 1px solid var(--outline);
  font-size: 12px; font-weight: 500;
  color: var(--on-surface);
}
.zr-explain {
  display: flex; gap: 8px; align-items: flex-start;
  background: rgba(168, 85, 247, 0.08);
  border: 1px solid rgba(168, 85, 247, 0.25);
  border-radius: 12px;
  padding: 10px 12px;
  font-size: 14px; line-height: 20px;
  color: var(--on-surface);
}
.zr-explain .msym { color: var(--ai-purple); font-size: 16px; margin-top: 2px; }
.zr-empty {
  text-align: center;
  background: var(--surface-container);
  border: 1px dashed var(--outline);
  border-radius: 16px;
  padding: 32px 24px;
  color: var(--on-surface-variant);
  font-size: 14px;
}
.zr-empty .msym { font-size: 32px; color: var(--on-surface-variant); }
.zr-empty h3 { font-size: 18px; color: var(--on-surface); margin: 8px 0 4px 0; padding: 0; }
.zr-empty p { margin: 4px 0; }
</style>
        """,
        unsafe_allow_html=True,
    )


def render_nav(health: dict[str, Any] | None) -> None:
    stats = ""
    if health:
        count = int(health.get("restaurants") or 0)
        llm_on = bool(health.get("llm_configured"))
        dot_cls = "zr-dot" if llm_on else "zr-dot off"
        ai_text = "AI ranking: On" if llm_on else "AI ranking: Off"
        stats = (
            '<div class="zr-nav-stats">'
            f'<span class="zr-count">{count:,} restaurants</span>'
            '<div class="zr-ai-pill">'
            f'<span class="{dot_cls}" role="status" aria-label="{ai_text}"></span>'
            f"<span>{ai_text}</span>"
            "</div></div>"
        )
    st.markdown(
        '<header class="zr-nav"><div class="zr-nav-inner">'
        '<div class="zr-brand">'
        f'<span class="zr-logo">{_icon("restaurant")}</span>'
        f'<span><span class="zr-brand-name">Zomato Reco</span>{_icon("auto_awesome", "spark")}</span>'
        "</div>"
        f"{stats}"
        "</div></header>",
        unsafe_allow_html=True,
    )


def render_hero() -> None:
    st.markdown(
        '<section class="zr-hero">'
        '<h1 class="zr-display">Find your next favourite place to eat in Bangalore</h1>'
        "<p>Tell us what you're craving — our AI picks the best spots for you.</p>"
        "</section>",
        unsafe_allow_html=True,
    )


def _stars_html(value: float) -> str:
    filled = int(round(value))
    stars = "".join(
        _icon("star", "fill") if i < filled else _icon("star") for i in range(5)
    )
    return f'<span class="zr-stars">{stars}</span>'


def render_card(card: dict[str, Any], index: int) -> None:
    name = html.escape(str(card.get("name") or "Restaurant"))
    cuisines = card.get("cuisines") or []
    chips = "".join(
        f'<span class="zr-chip">{html.escape(str(c))}</span>' for c in cuisines
    )
    rating = html.escape(_fmt_rating(card.get("rating")))
    votes = card.get("votes")
    votes_text = f"{int(votes):,} votes" if votes is not None else "votes N/A"
    cost = html.escape(_fmt_cost(card.get("cost_for_two")))
    location = html.escape(str(card.get("location") or "—"))
    rest_type = card.get("rest_type")
    explanation = card.get("explanation")

    meta = [
        f'<span>{_icon("location_on")}{location}</span>',
        f'<span>{_icon("payments")}{cost} for two</span>',
        f'<span>{_icon("groups")}{votes_text}</span>',
    ]
    if rest_type:
        meta.insert(1, f'<span>{_icon("storefront")}{html.escape(str(rest_type))}</span>')

    explain_html = ""
    if explanation:
        explain_html = (
            f'<div class="zr-explain">{_icon("auto_awesome")}'
            f"<span>{html.escape(str(explanation))}</span></div>"
        )

    st.markdown(
        '<article class="zr-card">'
        f'<div class="zr-rank">{index}</div>'
        '<div class="zr-card-body">'
        '<div class="zr-card-head">'
        f"<h3>{name}</h3>"
        f'<span class="zr-rating">{_icon("star", "fill")}{rating}</span>'
        "</div>"
        f'<div class="zr-card-meta">{"".join(meta)}</div>'
        f'<div class="zr-chips">{chips}</div>'
        f"{explain_html}"
        "</div></article>",
        unsafe_allow_html=True,
    )


def _on_location_change() -> None:
    if st.session_state.get("pref_location"):
        st.session_state.location_error = False


def _on_quick_cuisine() -> None:
    st.session_state.pref_cuisine = st.session_state.get("quick_cuisine") or ANY_CUISINE


def _on_cuisine_select() -> None:
    value = st.session_state.get("pref_cuisine")
    st.session_state.quick_cuisine = value if value in QUICK_CUISINES else None


def _on_submit() -> None:
    if not st.session_state.get("pref_location"):
        st.session_state.location_error = True
        return
    st.session_state.location_error = False
    st.session_state.submit_requested = True


def _load_facets(base: str) -> None:
    try:
        with st.spinner("Loading catalog facets…"):
            st.session_state.facets = fetch_facets(base)
            st.session_state.facets_error = None
    except httpx.ConnectError:
        st.session_state.facets = None
        st.session_state.facets_error = (
            f"Cannot reach the API at `{base}`. "
            "Start it with `uvicorn zomato_reco.main:app --reload --port 8000`, "
            "or set `API_BASE_URL` to the correct URL."
        )
    except httpx.TimeoutException:
        st.session_state.facets = None
        st.session_state.facets_error = (
            f"Timed out loading facets from `{base}`. Check that the API is healthy."
        )
    except httpx.HTTPStatusError as exc:
        st.session_state.facets = None
        st.session_state.facets_error = (
            f"Facets request failed ({exc.response.status_code}) from `{base}`."
        )
    except Exception as exc:  # noqa: BLE001
        st.session_state.facets = None
        st.session_state.facets_error = f"Could not load facets: {exc}"


def render_form(locations: list[str], cuisines: list[str], budgets: list[str]) -> None:
    st.session_state.setdefault("pref_budget", "medium" if "medium" in budgets else budgets[0])
    st.session_state.setdefault("pref_cuisine", ANY_CUISINE)
    st.session_state.setdefault("quick_cuisine", None)
    st.session_state.setdefault("pref_min_rating", DEFAULT_MIN_RATING)
    st.session_state.setdefault("pref_notes", "")
    st.session_state.setdefault("location_error", False)

    quick = [c for c in QUICK_CUISINES if c in cuisines]

    with st.container(key="pref_card"):
        st.selectbox(
            "Location",
            options=locations,
            index=None,
            placeholder="Search Bangalore neighbourhood (e.g. Indiranagar, Koramangala…)",
            key="pref_location",
            on_change=_on_location_change,
        )
        if st.session_state.location_error:
            st.markdown(
                f'<p class="zr-field-error" role="alert">{_icon("error")}'
                "<span>Please choose a location</span></p>",
                unsafe_allow_html=True,
            )

        st.segmented_control(
            "Budget for two",
            options=budgets,
            format_func=lambda b: BUDGET_LABELS.get(b, str(b).title()),
            required=True,
            width="stretch",
            key="pref_budget",
        )

        st.selectbox(
            "Cuisine (optional)",
            options=[ANY_CUISINE, *cuisines],
            format_func=lambda c: "Any cuisine" if c == ANY_CUISINE else c,
            placeholder="Add cuisine (North Indian, Biryani, Cafe…)",
            key="pref_cuisine",
            on_change=_on_cuisine_select,
        )
        if quick:
            st.pills(
                "Popular cuisines",
                options=quick,
                label_visibility="collapsed",
                key="quick_cuisine",
                on_change=_on_quick_cuisine,
            )

        rating_value = float(st.session_state.pref_min_rating)
        st.markdown(
            '<div class="zr-row">'
            '<span class="zr-label">Minimum rating</span>'
            f'<span class="zr-badge">{_icon("star", "fill")}{rating_value:.1f}</span>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.slider(
            "Minimum rating",
            min_value=0.0,
            max_value=5.0,
            step=0.5,
            label_visibility="collapsed",
            key="pref_min_rating",
        )
        st.markdown(
            '<div class="zr-scale">'
            "<span>0.0 (Any)</span>"
            f"{_stars_html(rating_value)}"
            "<span>5.0</span>"
            "</div>",
            unsafe_allow_html=True,
        )

        st.text_area(
            "Anything else? (optional)",
            max_chars=NOTES_MAX,
            height=96,
            placeholder="e.g. rooftop seating, good for a date, quick lunch, vegetarian-friendly…",
            key="pref_notes",
        )

        st.button(
            "Get recommendations",
            type="primary",
            icon=":material/auto_awesome:",
            width="stretch",
            key="get_recommendations",
            on_click=_on_submit,
        )


def _build_payload() -> dict[str, Any]:
    payload: dict[str, Any] = {
        "location": st.session_state.pref_location,
        "budget": st.session_state.pref_budget,
        "min_rating": float(st.session_state.pref_min_rating),
    }
    cuisine = st.session_state.get("pref_cuisine")
    if cuisine and cuisine != ANY_CUISINE:
        payload["cuisine"] = cuisine
    notes_clean = (st.session_state.get("pref_notes") or "").strip()
    if notes_clean:
        payload["notes"] = notes_clean[:NOTES_MAX]
    return payload


def render_results(result: dict[str, Any], base: str) -> None:
    status = result["status"]
    body = result["body"]

    if status == 400:
        detail = body.get("detail") if isinstance(body, dict) else body
        st.error(f"Could not use those preferences: {detail}")
        return

    if status != 200 or not isinstance(body, dict):
        st.error(
            f"Recommendation request failed (HTTP {status}) against `{base}`. "
            "Check the API logs and try again."
        )
        return

    source = body.get("source")
    notice = body.get("notice")
    summary = body.get("summary")
    recommendations = body.get("recommendations") or []
    relax = body.get("relax")
    applied = body.get("applied_filters") or {}
    candidate_count = body.get("candidate_count", 0)

    if recommendations:
        source_text = "AI-ranked" if source == "llm" else "Popularity-ranked"
        st.markdown(
            '<div class="zr-results-head">'
            "<h2>Top picks for you</h2>"
            f'<div class="zr-results-meta">{len(recommendations[:5])} recommendations · '
            f"{int(candidate_count):,} matched your filters · {source_text}</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        if source == "heuristic":
            banner = notice or (
                "Showing popularity-based ranking because the language model was unavailable."
            )
            st.markdown(
                f'<div class="zr-notice">{_icon("info")}<span>{html.escape(str(banner))}</span></div>',
                unsafe_allow_html=True,
            )
        if summary:
            st.markdown(
                f'<div class="zr-summary">{_icon("auto_awesome")}'
                f"<span>{html.escape(str(summary))}</span></div>",
                unsafe_allow_html=True,
            )
        for i, card in enumerate(recommendations[:5], start=1):
            if isinstance(card, dict):
                render_card(card, i)
        return

    filter_bits = [
        f"location={applied.get('location', payload_get(result, 'location'))}",
        f"budget={applied.get('budget', payload_get(result, 'budget'))}",
    ]
    if applied.get("cuisine") or payload_get(result, "cuisine"):
        filter_bits.append(
            f"cuisine={applied.get('cuisine') or payload_get(result, 'cuisine')}"
        )
    if float(applied.get("min_rating") or payload_get(result, "min_rating") or 0) > 0:
        filter_bits.append(
            f"min_rating={applied.get('min_rating', payload_get(result, 'min_rating'))}"
        )
    relax_html = f"<p>{html.escape(str(relax))}</p>" if relax else ""
    st.markdown(
        '<div class="zr-results-head"></div>'
        '<div class="zr-empty">'
        f'{_icon("search_off")}'
        "<h3>No restaurants matched those filters</h3>"
        f"<p>Active filters: {html.escape(', '.join(filter_bits))}</p>"
        f"{relax_html}"
        "</div>",
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(
        page_title="Zomato Reco — Bangalore Restaurant Recommender",
        page_icon=":material/restaurant:",
        layout="centered",
        initial_sidebar_state="collapsed",
    )
    _inject_styles()

    base = api_base_url()

    if "health" not in st.session_state:
        st.session_state.health = fetch_health(base)
    render_nav(st.session_state.health)
    render_hero()

    if "facets" not in st.session_state:
        _load_facets(base)

    if st.session_state.get("facets_error"):
        st.error(st.session_state.facets_error)
        if st.button("Retry loading facets"):
            for key in ("facets", "facets_error", "health"):
                st.session_state.pop(key, None)
            st.rerun()
        return

    facets = st.session_state.facets or {}
    locations: list[str] = list(facets.get("locations") or [])
    cuisines: list[str] = list(facets.get("cuisines") or [])
    budgets = list(facets.get("budgets") or BUDGETS)

    if not locations:
        st.warning("The API returned no locations. Re-run ingest and restart the API.")
        return

    render_form(locations, cuisines, budgets)

    if st.session_state.pop("submit_requested", False):
        payload = _build_payload()
        with st.spinner("Finding recommendations…"):
            status, body = post_recommendations(base, payload)
        st.session_state.last_result = {
            "status": status,
            "body": body,
            "payload": payload,
        }

    result = st.session_state.get("last_result")
    if result:
        render_results(result, base)


def payload_get(result: dict[str, Any], key: str) -> Any:
    payload = result.get("payload") or {}
    return payload.get(key)


if __name__ == "__main__":
    main()
