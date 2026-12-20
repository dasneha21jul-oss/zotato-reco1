# Architecture

AI-powered restaurant recommendation service for the Zomato use case in [problemStatement.md](problemStatement.md).

The application loads a real restaurant catalog, filters it with the user's hard preferences, and asks an LLM to rank a short candidate list and explain each pick in plain language. Structured fields (name, cuisine, rating, cost) always come from the catalog. The model only ranks and writes explanations.

## Scope

**In scope**

- One-time ingestion and cleaning of [ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation)
- Preference form: location, budget, cuisine, minimum rating, free-text extras
- Deterministic filtering, then LLM ranking with explanations and an optional summary
- A small web UI that shows the top recommendations

**Dataset constraint**

The Hugging Face corpus is a Bangalore Zomato dump (about 51,700 rows, 93 neighborhoods). Addresses and `listed_in(city)` are Bangalore areas, not a multi-city catalog. The problem statement's "Delhi, Bangalore" examples do not match this file. Location in this app means a Bangalore neighborhood or listing area (Banashankari, Indiranagar, Koramangala). A request for another city returns an empty result that says the catalog only covers Bangalore.

**Out of scope**

- Live Zomato search, booking, or payments
- User accounts, saved history, and personalization across sessions
- Training or fine-tuning a model
- Vector search over full review text (reviews are too large and noisy for v1)
- Maps / geolocation (dataset has addresses but no coordinates)

## Design principles

1. **Filter before the model.** Hard constraints (place, cuisine, budget, minimum rating) are applied in code. The LLM never sees the full 51k rows.
2. **Facts stay in the catalog.** The response joins model output back to stored rows by id. The model cannot invent a rating, cost, or restaurant.
3. **Small context.** Send at most 15 candidates, and only short fields. Do not send `reviews_list` or `menu_item`.
4. **Fail open to a ranked list.** If the LLM is down or returns invalid JSON, show the heuristic ranking with a short notice and no fabricated explanation.
5. **One process for serving.** A modular monolith is enough: ingest once, serve reads from a local cleaned table.

## Mapping to the problem statement

| Problem-statement stage | Architecture component |
| --- | --- |
| Data ingestion | Offline ingest job → `restaurants.parquet` + `meta.json` |
| User input | Preference form + `Preference parser` (`POST /recommendations` body) |
| Integration layer | Candidate retriever + prompt builder |
| Recommendation engine | Heuristic ranker → LLM adapter → response parser (+ fallback) |
| Output display | Streamlit cards (name, cuisine, rating, cost, explanation) |

## System context

```mermaid
flowchart LR
  user[User]
  ui[Web UI]
  api[Recommendation API]
  catalog[(Cleaned catalog)]
  llm[LLM provider]

  hf[Hugging Face dataset] --> ingest[Ingestion job]
  ingest --> catalog
  user --> ui --> api
  api --> catalog
  api --> llm
  llm --> api
  api --> ui
```

| Actor | Responsibility |
| --- | --- |
| User | Enters preferences and reads ranked restaurants |
| Web UI | Form, validation messages, recommendation cards |
| Recommendation API | Validates input, filters, calls the LLM, shapes the response |
| Ingestion job | Downloads, cleans, deduplicates, writes the local catalog |
| LLM provider | Ranks candidate ids and writes explanations. OpenAI-compatible HTTP API so the provider can be swapped |

## Logical architecture

```mermaid
flowchart TB
  subgraph client [Client]
    form[Preference form]
    cards[Result cards]
  end

  subgraph app [Application]
    routes[HTTP routes]
    prefs[Preference parser]
    retrieve[Candidate retriever]
    rank[Heuristic ranker]
    prompt[Prompt builder]
    parse[Response parser]
  end

  subgraph data [Data]
    parquet[restaurants.parquet]
  end

  subgraph model [Model]
    chat[Chat completions]
  end

  form --> routes --> prefs --> retrieve
  parquet --> retrieve
  retrieve --> rank --> prompt --> chat --> parse --> cards
```

Each box is a module with one job. Routes do not filter rows. The retriever does not call the LLM. The parser does not trust free-form prose as restaurant facts.

### Module responsibilities

| Module | Owns | Must not do |
| --- | --- | --- |
| `ingest` | Download, clean, dedupe, write parquet | Serve HTTP or call LLM |
| `catalog` | Load parquet, facets, row lookup by id | Apply LLM logic |
| `preferences` | Validate and normalize request body | Query the table |
| `retrieve` | Hard filters (location, cuisine, budget, rating) | Rank for the user or call LLM |
| `rank` | Heuristic score for candidate shortlist / fallback | Build prompts |
| `prompt` | System + user messages and candidate JSON shape | Parse model output |
| `llm` | HTTP call, timeout, retry | Trust content without parse step |
| `parse` | JSON extract, schema check, id join | Invent catalog fields |
| `ui` | Form + cards over HTTP | Import retriever directly |

## Request flow

```mermaid
sequenceDiagram
  actor User
  participant UI
  participant API
  participant Catalog
  participant LLM

  User->>UI: location, budget, cuisine, min rating, notes
  UI->>API: POST /recommendations
  API->>API: validate preferences
  API->>Catalog: filter by location, cuisine, budget, rating
  Catalog-->>API: matching rows
  API->>API: score and keep top 15
  alt no candidates
    API-->>UI: empty state with the filter that eliminated everything
  else candidates found
    API->>LLM: system prompt + candidate JSON + soft preferences
    LLM-->>API: ranked ids, explanations, summary
    API->>API: drop unknown ids, attach catalog fields
    API-->>UI: top recommendations
  end
  UI-->>User: name, cuisine, rating, cost, explanation
```

Target latency for a warm catalog is dominated by the LLM call (a few seconds). Filtering a ~10–20k deduplicated table in memory is negligible.

## Components

### Ingestion

Runs offline, not on each request.

1. Load the `train` split with the Hugging Face `datasets` library.
2. Keep the columns the product needs. Drop `url`, `phone`, `reviews_list`, and `menu_item` from the serving table. `reviews_list` can be megabytes per row and is the reason the raw file is about 574 MB.
3. Clean fields (see [Cleaned record](#cleaned-record)).
4. Drop rows with no name. Rows missing cuisine stay (marked unknown) so users who omit cuisine still see them.
5. Deduplicate on normalized `name` + `address`. The same restaurant appears many times because `listed_in(type)` and `listed_in(city)` repeat it. Keep the row with the highest `votes`, then the highest `rating`.
6. Write `data/restaurants.parquet` plus `data/meta.json` (row count, generated time, source revision).

Re-run ingestion when the dataset revision changes. The API refuses to start if the parquet file is missing.

### Catalog

Load parquet into memory at startup as a columnar table (Polars preferred; pandas acceptable). Expose:

- `filter(preferences) -> list[Restaurant]`
- `get(id) -> Restaurant | None`
- `distinct_locations() -> list[str]`
- `distinct_cuisines() -> list[str]`

Locations offered in the UI are the union of cleaned `location` and `listed_in_city`, sorted. Cuisines are the exploded unique tokens, sorted. Both lists are computed once at startup.

### Preference parser

Accepts the API body and normalizes it:

| Field | Rule |
| --- | --- |
| `location` | Required. Case-insensitive match against known neighborhoods. Unknown value is a 400 with the closest names only if a simple prefix match exists; otherwise 400 listing that the catalog is Bangalore neighborhoods. |
| `budget` | Required. One of `low`, `medium`, `high`. |
| `cuisine` | Optional. Matched as a case-insensitive substring against any cuisine token. Empty means no cuisine filter. |
| `min_rating` | Optional. Number from 0 to 5. Default `0`. Rows with a null rating fail any `min_rating` > 0. |
| `notes` | Optional free text, max 500 characters. Soft preferences only (family-friendly, quick service, outdoor seating). Never used as a hard filter in v1. |

### Candidate retriever

Hard filters, all AND:

- **Location.** `location` equals the request, or `listed_in_city` equals it. Neighborhood match is exact after case-fold and trim, so "Banashankari" does not pull every Bangalore row.
- **Cuisine.** At least one cuisine token contains the requested cuisine. "Indian" matches "North Indian".
- **Budget.** `cost_for_two` falls in the band below. Null cost is excluded when a budget is set.
- **Rating.** `rating >= min_rating`.

Default budget bands are configuration, not statistics computed from the file. They are rupees for two people, which is what `approx_cost(for two people)` stores:

| Budget | `cost_for_two` (INR) |
| --- | --- |
| low | ≤ 400 |
| medium | 401–800 |
| high | ≥ 801 |

If a band returns zero rows, the API responds with `candidates: 0` and a `relax` hint (drop cuisine, lower the rating floor, or widen budget). It does not silently widen filters.

### Heuristic ranker

Order survivors before the LLM so the prompt holds the strongest options, not an arbitrary 15.

```
score = rating_or_zero * ln(1 + votes)
      + 0.15 * cuisine_token_hits
      + 0.05 if online_order and notes mention delivery
      + 0.05 if book_table and notes mention booking or family
```

`rating_or_zero` uses 0 only for ordering when rating is null. Those rows still fail a positive `min_rating`. Take the top 15. Ties break by votes, then name.

This score is an input order for the model. The user-visible order is the model's rank, unless the fallback path is used.

### Prompt builder

System prompt, fixed:

- You recommend only from the JSON candidates.
- You must return JSON matching the schema.
- Every `restaurant_id` must be copied from the input.
- Do not change names, ratings, costs, or cuisines.
- Rank at most 5.
- `explanation` is 1–2 sentences and must cite a concrete field (cuisine, cost, rating, votes, rest type, liked dishes, or the user's notes).
- If notes cannot be verified from the fields, say the catalog does not confirm that preference.
- `summary` is one or two sentences across the set, or an empty string.

User message:

- Normalized preferences
- The 15 candidates as a JSON array of the serving fields listed below

Candidate payload per restaurant:

`id`, `name`, `location`, `cuisines`, `rating`, `votes`, `cost_for_two`, `rest_type`, `online_order`, `book_table`, `dish_liked` (truncated to 180 characters), `listed_in_type`

### Response parser

1. Read the assistant message as JSON. If the provider wrapped it in a markdown fence, strip one fence and parse again.
2. Validate with a schema: `summary` string, `recommendations` array of `{restaurant_id, rank, explanation}`.
3. Discard ids that were not in the candidate set.
4. Sort by `rank`, keep the first 5 unique ids.
5. Join each id to the catalog row. The card's name, cuisine, rating, and cost come from that row.
6. If fewer than one valid id remains, use the fallback.

### Fallback ranker

Same top 5 as the heuristic list. `explanation` is omitted. `summary` is empty. `source` is `heuristic` instead of `llm`, and `notice` tells the UI to say recommendations are ordered by rating and popularity because the language model was unavailable.

### Web UI

Single page:

- Dropdowns for location and cuisine, filled from `GET /catalog/facets`
- Budget as three choices
- Minimum rating as a number or slider, 0–5 step 0.1
- Notes textarea
- Submit calls `POST /recommendations`
- Results: up to 5 cards with name, cuisines, rating (and votes), estimated cost for two, and the explanation
- A one-line summary above the cards when present
- Empty state quotes which filter left zero rows
- Loading state while the LLM call is in flight
- Banner when `source` is `heuristic`

No map. The dataset has addresses but no coordinates.

## Data

### Source columns

| Source column | Use |
| --- | --- |
| `name` | Display and dedupe |
| `address` | Dedupe; not shown on the card in v1 |
| `location` | Neighborhood filter and display |
| `listed_in(city)` | Alternate location match |
| `listed_in(type)` | Context for the model (Buffet, Cafes, Delivery, …) |
| `cuisines` | Filter and display |
| `rate` | Parsed to a 0–5 rating |
| `votes` | Ranking signal |
| `approx_cost(for two people)` | Budget filter and display |
| `rest_type` | Soft context (Quick Bites, Casual Dining, Cafe, …) |
| `online_order`, `book_table` | Yes/No flags for the model |
| `dish_liked` | Short highlight, truncated |
| `url`, `phone`, `reviews_list`, `menu_item` | Not stored for serving |

### Cleaned record

| Field | Type | Cleaning |
| --- | --- | --- |
| `id` | string | Stable hash of normalized name + address |
| `name` | string | Strip; fix common mojibake where cheap (for example `Ã©` → `é`) |
| `address` | string | Strip |
| `location` | string | Strip; this is the neighborhood |
| `listed_in_city` | string | Strip |
| `listed_in_type` | string | Strip |
| `cuisines` | list of string | Split on comma, trim, drop empties |
| `rating` | float or null | Take the number before `/` in values like `4.1/5`. `NEW`, `-`, and blanks become null |
| `votes` | int | Already numeric; default 0 |
| `cost_for_two` | int or null | Remove commas and non-digits |
| `rest_type` | string or null | Strip |
| `online_order` | bool | `Yes` → true |
| `book_table` | bool | `Yes` → true |
| `dish_liked` | string or null | Strip; truncate to 180 characters at ingest |

### Storage

- `data/restaurants.parquet` is the only serving store.
- No database in v1. The table fits in memory after reviews are dropped and duplicates collapse (expect on the order of 10–20k unique restaurants; measure and record the count in `meta.json` during the first ingest).
- Facets are derived at startup, not stored separately.

```mermaid
flowchart LR
  raw[HF train split ~51.7k rows] --> clean[Clean + drop heavy cols]
  clean --> dedupe[Dedupe name+address]
  dedupe --> parquet[restaurants.parquet]
  parquet --> mem[In-memory catalog at API start]
```

## API

JSON over HTTP. Base URL local.

### `GET /health`

`200` with `{ "status": "ok", "restaurants": <int>, "llm_configured": <bool> }`.

### `GET /catalog/facets`

```json
{
  "city": "Bangalore",
  "locations": ["Banashankari", "Basavanagudi"],
  "cuisines": ["Chinese", "Italian", "North Indian"],
  "budgets": ["low", "medium", "high"]
}
```

### `POST /recommendations`

Request:

```json
{
  "location": "Banashankari",
  "budget": "medium",
  "cuisine": "Italian",
  "min_rating": 4.0,
  "notes": "family-friendly, quick service"
}
```

Response `200`:

```json
{
  "source": "llm",
  "notice": null,
  "summary": "Two casual Italian cafes in Banashankari sit inside your budget and clear a 4.0 rating.",
  "applied_filters": {
    "location": "Banashankari",
    "budget": "medium",
    "cuisine": "Italian",
    "min_rating": 4.0,
    "cost_min": 401,
    "cost_max": 800
  },
  "candidate_count": 9,
  "recommendations": [
    {
      "id": "rest_8f3a",
      "name": "Onesta",
      "cuisines": ["Pizza", "Cafe", "Italian"],
      "rating": 4.6,
      "votes": 2556,
      "cost_for_two": 600,
      "location": "Banashankari",
      "rest_type": "Casual Dining, Cafe",
      "explanation": "Rated 4.6 from 2556 votes with Italian and pizza on the menu, and 600 for two is inside the medium band."
    }
  ]
}
```

`cost_max` is null for the high band. `explanation` is null when `source` is `heuristic`.

Empty matches are `200` with `recommendations: []`, `candidate_count: 0`, and a `relax` hint — not HTTP 404.

Errors:

| Status | When |
| --- | --- |
| 400 | Missing location or budget, rating outside 0–5, notes over 500 characters, unknown location |
| 503 | Catalog file missing at startup (process should not pass health). Returned only if load fails after start |

LLM failures do not change the HTTP status. The body uses `source: "heuristic"` and a `notice`.

## LLM contract

Expected model JSON:

```json
{
  "summary": "string",
  "recommendations": [
    {
      "restaurant_id": "rest_8f3a",
      "rank": 1,
      "explanation": "1-2 sentences citing concrete fields"
    }
  ]
}
```

- Provider: any OpenAI-compatible `POST /chat/completions` endpoint (xAI Grok — the current default — OpenAI, Groq, OpenRouter, or a local server).
- Model name, base URL, and API key come from environment variables.
- Temperature `0.2` so rankings stay stable across repeats.
- `response_format: json_object` when the provider supports it; otherwise the parser still extracts JSON.
- Timeout 30 seconds, one retry on 429 or 5xx, then fallback.
- Max output tokens sized for 5 short explanations plus a summary (about 800 tokens).

The model is a ranker and writer, not a retriever. That keeps recommendations tied to rows the user could have seen in the filtered table.

## Tech stack

| Layer | Choice | Why |
| --- | --- | --- |
| Language | Python 3.11+ | Hugging Face `datasets`, Polars/pandas, and a small web app in one language |
| API | FastAPI | Typed request and response models, automatic schema |
| Tables | Polars | Fast filter on the cleaned frame; pandas is an acceptable substitute |
| Catalog file | Parquet | Columnar, compact once reviews are removed |
| LLM client | `openai` Python SDK pointed at a configurable base URL | One client, many providers |
| UI | Streamlit, calling the API over HTTP | Fast form and cards. The API stays usable without the UI |
| Config | `.env` via `pydantic-settings` | Keys stay out of code |
| Tests | pytest | Parser, filters, and budget bands without a live model |

Streamlit and FastAPI run as two processes in development. The UI is a client; it does not import the retriever.

## Repository layout

```
zomato/
  architecture.md
  problemStatement.md
  README.md
  .env.example
  pyproject.toml
  data/                      # gitignored except meta example
    restaurants.parquet
    meta.json
  src/zomato_reco/
    main.py                  # FastAPI app
    config.py
    ingest.py
    catalog.py
    preferences.py
    retrieve.py
    rank.py
    prompt.py
    llm.py
    schemas.py
  ui/
    app.py                   # Streamlit
  tests/
    test_clean.py
    test_retrieve.py
    test_parse.py
    test_rank.py
```

## Configuration

| Variable | Purpose |
| --- | --- |
| `ZOMATO_DATA_PATH` | Path to `restaurants.parquet` |
| `LLM_BASE_URL` | OpenAI-compatible base URL |
| `LLM_API_KEY` | Secret. Never committed |
| `LLM_MODEL` | Model id |
| `CANDIDATE_LIMIT` | Default 15 |
| `RESULT_LIMIT` | Default 5 |
| `BUDGET_LOW_MAX` | Default 400 |
| `BUDGET_MEDIUM_MAX` | Default 800 |
| `API_HOST` / `API_PORT` | Local bind defaults (`127.0.0.1:8000`) |

`.env.example` documents these with empty secrets. `.env` is gitignored.

## Non-functional requirements

| Concern | Target |
| --- | --- |
| Latency | Filter + heuristic < 100 ms on warm catalog; end-to-end dominated by LLM (typically 1–5 s) |
| Throughput | Single-user / demo scale; no horizontal sharding in v1 |
| Reliability | Recommendations still return when LLM fails (`source: heuristic`) |
| Catalog size | Fit cleaned table in process memory (~10–20k rows after dedupe) |
| Prompt size | ≤ 15 candidates; truncate `dish_liked`; never send reviews |
| Privacy | No PII collected; API key only in env; no logging of full prompts with secrets |

## Security

- Store `LLM_API_KEY` only in `.env` / process env; never commit it.
- Bound `notes` to 500 characters to limit prompt injection surface and token cost.
- Treat model output as untrusted: only accept ids present in the candidate set; display catalog fields for facts.
- Do not log API keys. Prefer logging request filters and `candidate_count`, not full candidate payloads in production.
- CORS: in local demo, allow the Streamlit origin only if the UI and API are on different ports.

## Observability

Minimal v1 logging (structured if easy, otherwise plain):

- Ingest: rows before/after dedupe, null rates for `rating` and `cost_for_two`, write path
- Request: normalized filters, `candidate_count`, `source` (`llm` | `heuristic`), latency ms
- LLM: status code / timeout / parse failure reason (no key, truncate body on error)

`GET /health` exposes restaurant count and whether an LLM key is configured.

## Failure behavior

| Failure | Behavior |
| --- | --- |
| Unknown location or bad body | 400, no LLM call |
| Zero rows after filters | 200, empty list, name the active filters + `relax` hint |
| LLM timeout, HTTP error, or invalid JSON | Heuristic top 5, `notice` set |
| LLM cites an id outside the candidate set | Drop that item |
| LLM returns duplicate ids | Keep the first |
| Missing rating on a row | Hidden when `min_rating` > 0; otherwise eligible and sorted as rating 0 |
| Duplicate restaurant across listing types | Collapsed at ingest |
| Missing parquet at startup | Process fails fast; health does not report ok |

## Build order

1. **Ingest and clean.** Script writes parquet. Print row counts before and after dedupe, null rates for rating and cost, and a sample of locations and cuisines.
2. **Catalog and filters.** Unit tests for location, cuisine substring, budget edges (400, 401, 800, 801), and min rating.
3. **API without the LLM.** `POST /recommendations` returns the heuristic top 5 so the UI can be built against a stable contract.
4. **LLM adapter and parser.** Tests feed fixture model text, including fenced JSON and an unknown id.
5. **UI.** Facets, submit, cards, empty state, heuristic notice.
6. **Wire provider.** Manual check with one neighborhood, one cuisine, and a notes string. Confirm every card's rating and cost match the parquet row.

## Local run (target)

```bash
# once
python -m zomato_reco.ingest
# API
uvicorn zomato_reco.main:app --reload --port 8000
# UI (separate process)
streamlit run ui/app.py
```

## Verification

- A known row such as a Banashankari Italian cafe appears when location, cuisine, budget, and rating all match its cleaned fields, and disappears when the rating floor is above its rating.
- Explanations on the `llm` path mention only restaurants whose ids were in the candidate payload.
- With `LLM_API_KEY` unset, the same request still returns 5 or fewer cards and `source: "heuristic"`.
- Facet dropdowns contain only values present in the cleaned catalog.
- A city name that is not a Bangalore neighborhood returns 400, not a guessed list from another city.
- Card `rating` / `cost_for_two` always equal the parquet values for that `id` (never the model's free text).

## Decision log

| Decision | Choice | Rationale |
| --- | --- | --- |
| Retrieval | Deterministic filters, not embeddings | Hard prefs are structured; reviews are too heavy for v1 |
| Serving store | Parquet in memory | Simple, fast enough after dedupe; no DB ops |
| Ranking | Heuristic shortlist + LLM reorder | Keeps prompt small; fails open without a model |
| Facts | Join by id from catalog | Stops hallucinated ratings/costs |
| UI | Streamlit client over FastAPI | Fast demo UI without coupling UI to retrieve logic |
| Location scope | Bangalore neighborhoods only | Matches the HF dataset, not the multi-city examples in the brief |
