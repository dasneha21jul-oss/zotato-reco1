# Implementation Plan

Phase-wise build plan for the AI-powered restaurant recommendation system defined in [problemStatement.md](problemStatement.md) and [architecture.md](architecture.md).

Each phase has a goal, tasks, deliverables, and exit criteria. Later phases assume earlier ones are done. Do not call the LLM until Phase 4; do not build the UI until the API contract is stable (Phase 3).

## Overview

| Phase | Name | Problem-statement stage | Outcome |
| --- | --- | --- | --- |
| 0 | Project scaffold | — | Runnable Python package, config, layout |
| 1 | Data ingestion | Data ingestion | Cleaned `restaurants.parquet` + `meta.json` |
| 2 | Catalog, filters, Groq setup | Integration layer (filter) + LLM provider choice | In-memory catalog + hard filters + Groq env defaults |
| 3 | API without LLM | User input + output (heuristic) | FastAPI with facets, health, heuristic recommendations |
| 4 | LLM ranking | Integration + recommendation engine | Prompt, adapter, parser, fallback |
| 5 | Web UI | Output display | Streamlit form and result cards |
| 6 | End-to-end polish | Full workflow | Manual verification, README, demo readiness |

```mermaid
flowchart LR
  p0[0 Scaffold] --> p1[1 Ingest]
  p1 --> p2[2 Catalog]
  p2 --> p3[3 API]
  p3 --> p4[4 LLM]
  p3 --> p5[5 UI]
  p4 --> p6[6 Polish]
  p5 --> p6
```

Phases 4 and 5 can overlap after Phase 3: the UI can target the heuristic API while the LLM path is wired.

---

## Phase 0 — Project scaffold

**Goal:** Create the repository layout and tooling so every later module has a home.

### Tasks

1. Initialize a Python 3.11+ project (`pyproject.toml`) with package name `zomato_reco`.
2. Create the directory layout from architecture:

   ```
   zomato/
     src/zomato_reco/
     ui/
     tests/
     data/
   ```

3. Add dependencies: `datasets`, `polars` (or `pandas`), `fastapi`, `uvicorn`, `openai`, `pydantic-settings`, `streamlit`, `pytest`, `python-dotenv` / settings stack as needed.
4. Add `.env.example` with all variables from the architecture config table (empty secrets).
5. Add `.gitignore` covering `.env`, `data/*.parquet`, `__pycache__`, `.venv`, etc. Keep `data/` tracked as a folder (e.g. `.gitkeep`); ignore the large parquet.
6. Stub empty modules: `config.py`, `schemas.py`, `ingest.py`, `catalog.py`, `preferences.py`, `retrieve.py`, `rank.py`, `prompt.py`, `llm.py`, `main.py`, `ui/app.py`.
7. Confirm `pytest` runs (even with zero tests) and the package imports.

### Deliverables

- `pyproject.toml` / installable package
- `.env.example`, `.gitignore`
- Empty module stubs matching architecture layout

### Exit criteria

- `pip install -e .` (or equivalent) succeeds
- Import `zomato_reco` works
- Layout matches [architecture.md](architecture.md) repository layout

---

## Phase 1 — Data ingestion

**Goal:** Offline job that turns the Hugging Face Zomato dump into a serving catalog. Maps to problem-statement **Data Ingestion**.

### Tasks

1. Implement `ingest.py` to load the `train` split from [ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation).
2. Keep only serving columns; drop `url`, `phone`, `reviews_list`, `menu_item`.
3. Clean fields per the **Cleaned record** table:
   - Parse `rate` → `rating` (null for `NEW`, `-`, blanks)
   - Parse `approx_cost(for two people)` → `cost_for_two` (strip commas)
   - Split `cuisines` into a list of tokens
   - Bool-normalize `online_order` / `book_table`
   - Truncate `dish_liked` to 180 characters
   - Generate stable `id` = hash(normalized name + address)
4. Drop rows with no name; keep rows with unknown cuisine.
5. Deduplicate on normalized `name` + `address`; keep highest `votes`, then highest `rating`.
6. Write `data/restaurants.parquet` and `data/meta.json` (row count before/after, null rates, timestamp, source revision).
7. Add `python -m zomato_reco.ingest` entry (or CLI) and log sample locations/cuisines.
8. Unit tests for cleaning helpers (`test_clean.py`): rating parse, cost parse, cuisine split, Yes/No bools, id stability.

### Deliverables

- Working ingest script
- `data/restaurants.parquet` + `data/meta.json` on disk after one run
- `tests/test_clean.py`

### Exit criteria

- Ingest completes without loading full `reviews_list` into the serving table
- `meta.json` records before/after dedupe counts (expect ~10–20k unique rows after dedupe)
- Cleaning tests pass
- Sample neighborhood names are Bangalore areas (e.g. Banashankari), not multi-city labels

---

## Phase 2 — Catalog, hard filters, and Groq LLM setup

**Goal:** Load the parquet in memory, apply deterministic preference filters, and lock in **Groq** as the OpenAI-compatible LLM provider for ranking/explanations (wired live in Phase 4). Maps to problem-statement **Integration Layer** (filter/prepare data) plus provider choice for the **Recommendation Engine**.

### LLM provider (Groq)

> **Update:** the project has since moved from Groq to **xAI Grok**. Current defaults are `LLM_BASE_URL=https://api.x.ai/v1` and `LLM_MODEL=grok-4.20-0309-non-reasoning`, with an xAI key (`xai-…`) in `LLM_API_KEY`. No code changes were needed because `llm.py` uses the generic OpenAI-compatible client. The Groq details below are kept as the original plan.

Use Groq’s OpenAI-compatible Chat Completions API so `llm.py` stays provider-swappable via env:

| Setting | Groq value |
| --- | --- |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_API_KEY` | Groq API key from [console.groq.com](https://console.groq.com) (never commit) |
| `LLM_MODEL` | `openai/gpt-oss-120b` |

Phase 2 configures and documents Groq; it does **not** require a live Groq call for catalog/filter tests. Ranking prompts and the HTTP adapter are still completed in Phase 4 against this Groq base URL. If `LLM_API_KEY` is empty, later phases keep the heuristic fallback.

### Tasks

1. Implement `catalog.py`:
   - Load parquet at startup into Polars (or pandas)
   - `filter(preferences)`, `get(id)`, `distinct_locations()`, `distinct_cuisines()`
2. Implement `preferences.py` + request schemas:
   - Required: `location`, `budget` (`low` | `medium` | `high`)
   - Optional: `cuisine`, `min_rating` (default 0), `notes` (max 500 chars)
   - Normalize case/trim; reject unknown locations with 400 semantics (closest prefix names only when applicable; otherwise Bangalore-only message)
3. Implement `retrieve.py` with AND filters:
   - Location: exact match on `location` or `listed_in_city`
   - Cuisine: case-insensitive substring on any cuisine token
   - Budget bands: low ≤ 400, medium 401–800, high ≥ 801 (configurable)
   - Rating: `rating >= min_rating`; null rating fails any positive floor
4. Implement `rank.py` heuristic score for shortlist / fallback:

   ```
   score = rating_or_zero * ln(1 + votes)
         + 0.15 * cuisine_token_hits
         + 0.05 if online_order and notes mention delivery
         + 0.05 if book_table and notes mention booking or family
   ```

   Take top `CANDIDATE_LIMIT` (default 15); ties by votes, then name.
5. Wire budget limits and limits from `config.py` / env.
6. Configure Groq as the default LLM provider:
   - Update `.env.example` (and `config.py` defaults) to Groq’s base URL and a Groq model id
   - Document that `LLM_API_KEY` is a Groq key; leave it empty in examples
   - Confirm `llm_configured` is true only when the Groq key is set (no network call required in this phase)
7. Tests (`test_retrieve.py`, `test_rank.py`):
   - Location exactness (Banashankari ≠ all Bangalore)
   - Cuisine substring ("Indian" matches "North Indian")
   - Budget edges: 400, 401, 800, 801
   - Min rating with null ratings
   - Heuristic ordering smoke test on a fixture frame
   - Settings defaults point at Groq (`LLM_BASE_URL` / `LLM_MODEL`) without requiring a live key

### Deliverables

- `catalog.py`, `preferences.py`, `retrieve.py`, `rank.py`, `config.py`, `schemas.py` (shared types)
- Groq-oriented `.env.example` / settings defaults
- Filter and rank unit tests

### Exit criteria

- Filtering a fixture of cleaned rows matches architecture rules
- Zero-match path can report which filters were active (needed later for `relax` hints)
- Config defaults target Groq (`https://api.groq.com/openai/v1` + `openai/gpt-oss-120b`); catalog/filter tests still run offline without a Groq key
- Live Groq ranking/explanations remain Phase 4 (using this config)
---

## Phase 3 — Recommendation API (heuristic only)

**Goal:** Expose HTTP endpoints so the UI and LLM can be built against a stable contract. User preferences enter via JSON; results return as structured cards without explanations yet.

### Tasks

1. Implement FastAPI app in `main.py` with lifespan: load catalog or fail fast if parquet is missing.
2. Implement endpoints:
   - `GET /health` → status, restaurant count, `llm_configured`
   - `GET /catalog/facets` → city `Bangalore`, locations, cuisines, budgets
   - `POST /recommendations` → validate prefs → retrieve → heuristic top `RESULT_LIMIT` (5)
3. Response shape matches architecture:
   - `source: "heuristic"`, `notice` optional, `summary` empty/null, `explanation` null on each card
   - `applied_filters`, `candidate_count`, `recommendations[]` with catalog fields only
   - Empty matches: `200` with `recommendations: []` and a `relax` hint (not 404)
4. Error mapping: 400 for bad body / unknown location; process must not start healthy without parquet.
5. Manual smoke: `uvicorn zomato_reco.main:app --reload --port 8000` and hit health + facets + recommendations with curl/httpie.

### Deliverables

- Runnable FastAPI service
- OpenAPI schema reflecting request/response models
- Documented local run command for the API

### Exit criteria

- Known Banashankari + Italian + medium + min_rating request returns matching rows when they exist in parquet
- Raising `min_rating` above a row’s rating removes it
- Non-Bangalore city name → 400
- Without LLM key, recommendations still return with `source: "heuristic"`

---

## Phase 4 — LLM recommendation engine (Groq)

**Goal:** Rank up to 15 candidates with **Groq** (configured in Phase 2), explain picks, and fall back safely. Maps to problem-statement **Recommendation Engine** and the rest of the **Integration Layer**.

### Tasks

1. Implement `prompt.py`:
   - Fixed system prompt (JSON-only, ids from candidates, ≤5 ranks, cite concrete fields, no invented facts)
   - User message: normalized preferences + candidate JSON payload fields listed in architecture
2. Implement `llm.py` against Groq’s OpenAI-compatible endpoint:
   - Chat completions via Phase 2 settings: `LLM_BASE_URL=https://api.groq.com/openai/v1`, `LLM_API_KEY` (Groq), `LLM_MODEL=openai/gpt-oss-120b`
   - Temperature 0.2, ~800 max tokens, 30s timeout, one retry on 429/5xx
   - Prefer `response_format: json_object` when Groq supports it for `openai/gpt-oss-120b`; otherwise parse JSON from content
3. Implement response parser (in `llm.py` or `parse` helper):
   - Strip optional markdown fence; validate schema
   - Drop unknown ids; dedupe; sort by `rank`; keep ≤5
   - Join ids to catalog for name, cuisine, rating, cost
4. Wire into `POST /recommendations`:
   - If Groq key configured and candidates exist → call Groq → parse → `source: "llm"`
   - On timeout, HTTP error, or invalid JSON → heuristic top 5, `source: "heuristic"`, set `notice`
5. Tests (`test_parse.py`):
   - Valid JSON fixture
   - Fenced markdown JSON
   - Unknown `restaurant_id` dropped
   - Duplicate ids: keep first
   - Empty valid set → triggers fallback behavior
6. Optional: fixture-based test that mocks the HTTP client (no live Groq key required in CI).
7. Manual check with a real Groq key: one neighborhood + cuisine + notes; confirm card facts match parquet.

### Deliverables

- `prompt.py`, Groq-backed LLM client, parser, fallback path
- Parser/unit tests
- Live path works when `.env` has a valid Groq `LLM_API_KEY`

### Exit criteria

- Card `rating` / `cost_for_two` always equal parquet values for that `id`
- Explanations only for ids that were in the candidate payload
- Unset Groq `LLM_API_KEY` → same request still returns ≤5 cards with `source: "heuristic"`
- Invalid model JSON does not produce HTTP 5xx for recommendations

---

## Phase 5 — Web UI

**Goal:** User-friendly preference form and recommendation cards. Maps to problem-statement **User Input** and **Output Display**.

### Tasks

1. Implement Streamlit `ui/app.py` as an HTTP client only (no direct import of retriever/catalog).
2. On load, fetch `GET /catalog/facets` and populate location and cuisine dropdowns.
3. Form controls:
   - Location dropdown (required)
   - Budget: low / medium / high
   - Cuisine dropdown or searchable select (optional / “Any”)
   - Min rating slider 0–5 step 0.1
   - Notes textarea (soft preferences)
4. Submit → `POST /recommendations` with loading state.
5. Render:
   - Optional one-line `summary` above cards
   - Up to 5 cards: name, cuisines, rating (+ votes), cost for two, explanation
   - Banner when `source` is `heuristic`
   - Empty state quoting filters + `relax` hint
   - Validation / API 400 messages surfaced clearly
6. Configure API base URL via env or Streamlit secrets for local `http://127.0.0.1:8000`.

### Deliverables

- Streamlit app runnable via `streamlit run ui/app.py`
- UI covers success, empty, error, loading, and heuristic-notice states

### Exit criteria

- Facet dropdowns only show cleaned-catalog values
- Full happy path: submit preferences → see ranked cards with explanations when LLM is up
- Heuristic banner appears when API returns `source: "heuristic"`
- UI never invents restaurant facts; it only displays API fields

---

## Phase 6 — End-to-end polish and verification

**Goal:** Demo-ready system with docs and the architecture verification checklist satisfied.

### Tasks

1. Write `README.md`: problem summary, Bangalore location constraint, setup, ingest once, run API + UI, env vars, example request.
2. Confirm CORS only if needed for local dual-port demo.
3. Add minimal structured/plain logging: ingest stats; request filters + `candidate_count` + `source` + latency; LLM failure reason without keys or full prompts.
4. Run the architecture **Verification** checklist end-to-end.
5. Record measured unique restaurant count and sample latency in README or `meta.json` notes if useful for the demo.
6. Optional hardening: bound notes length in UI to match API; disable submit until location/budget chosen.

### Verification checklist

- [ ] Known Banashankari Italian (or similar) appears when all hard filters match and disappears when `min_rating` is too high
- [ ] LLM explanations only reference candidate ids
- [ ] No API key → heuristic results still returned
- [ ] Facets ⊆ cleaned catalog values
- [ ] Non-neighborhood city name → 400
- [ ] Card rating/cost always match parquet for that id
- [ ] Zero candidates → empty list + `relax` hint, not a crash

### Deliverables

- `README.md`
- Passing unit tests + manual E2E pass
- Demo script (two terminals: API + Streamlit)

### Exit criteria

- Local run commands from architecture work:

  ```bash
  python -m zomato_reco.ingest
  uvicorn zomato_reco.main:app --reload --port 8000
  streamlit run ui/app.py
  ```

- Problem-statement workflow is complete: ingest → preferences → filter → LLM rank/explain → display

---

## Suggested timeline (flexible)

| Phase | Effort guide | Depends on |
| --- | --- | --- |
| 0 Scaffold | 0.5 day | — |
| 1 Ingest | 1–1.5 days | Phase 0 |
| 2 Catalog / filters | 1–1.5 days | Phase 1 |
| 3 Heuristic API | 1 day | Phase 2 |
| 4 LLM path | 1–2 days | Phase 3 |
| 5 UI | 1 day | Phase 3 (LLM optional) |
| 6 Polish | 0.5–1 day | Phases 4–5 |

Total rough range: **~6–9 days** for a single developer, depending on dataset quirks and LLM provider setup.

---

## Out of scope (do not implement in these phases)

Aligned with architecture: live Zomato APIs, bookings/payments, user accounts, fine-tuning, vector search over reviews, maps/geolocation, multi-city catalogs beyond Bangalore neighborhoods.

---

## Definition of done (project)

The project is done when:

1. A user can enter Bangalore neighborhood, budget, optional cuisine/rating/notes in the UI.
2. The system filters the cleaned catalog, shortlists ≤15, and returns ≤5 recommendations.
3. With an LLM configured, each card has a short explanation citing real fields; facts come from the catalog join.
4. With the LLM unavailable, the user still sees a heuristically ranked list and a clear notice.
5. Unit tests cover cleaning, filters, ranking, and response parsing without requiring a live model.
