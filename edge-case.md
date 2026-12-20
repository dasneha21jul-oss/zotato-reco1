# Edge Cases & Corner Scenarios

Edge cases and corner scenarios for every phase in [implementation-plan.md](implementation-plan.md), aligned with [architecture.md](architecture.md) and [problemStatement.md](problemStatement.md).

**Legend**

| Column | Meaning |
| --- | --- |
| Scenario | What goes wrong or is unusual |
| Expected behavior | Correct system response |
| Test via | Suggested check (unit / API / UI / manual) |

---

## Phase 0 — Project scaffold

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P0-01 | Python version &lt; 3.11 | Install/docs fail clearly; do not claim support | Manual |
| P0-02 | Missing optional runtime deps (e.g. Streamlit not installed yet) | Package still imports core modules; UI fails only when launched | Manual |
| P0-03 | `.env` accidentally committed | Prevented by `.gitignore`; secrets never in repo | Manual / review |
| P0-04 | `data/*.parquet` committed | Prevented by `.gitignore`; only `.gitkeep` / empty folder tracked | Manual / review |
| P0-05 | Empty `.env.example` secrets | Documented placeholders only; app starts without real keys (heuristic path later) | Manual |
| P0-06 | Editable install from wrong cwd | `pip install -e .` from repo root works; imports resolve as `zomato_reco` | Manual |
| P0-07 | `pytest` with zero tests | Exits green (or skip-ok), not an import error | Unit |
| P0-08 | Module stubs imported before implementation | Import succeeds; calling unimplemented functions fails loudly (NotImplemented / clear error), not silent wrong results | Unit |

---

## Phase 1 — Data ingestion

### Source & load

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P1-01 | Hugging Face download fails (network / 404 / auth) | Ingest aborts with a clear error; no partial corrupt parquet left as “success” | Manual |
| P1-02 | Dataset revision changes | Re-run ingest regenerates parquet + updates `meta.json` source revision | Manual |
| P1-03 | Raw file includes huge `reviews_list` / `menu_item` | Columns dropped before write; serving parquet stays small | Unit / manual size check |
| P1-04 | Disk full or `data/` not writable | Fail with IO error; do not claim ingest succeeded | Manual |
| P1-05 | Re-run ingest over existing parquet | Overwrites atomically or replace safely; `meta.json` refreshed | Manual |

### Cleaning

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P1-06 | `rate` = `4.1/5` | `rating` = `4.1` | Unit |
| P1-07 | `rate` = `NEW`, `-`, blank, null | `rating` = null | Unit |
| P1-08 | `rate` malformed (e.g. `4.1`, `4.1/`, text) | Parse number when possible; else null — never crash ingest | Unit |
| P1-09 | `approx_cost` = `1,200` | `cost_for_two` = `1200` | Unit |
| P1-10 | `approx_cost` blank / null / non-numeric | `cost_for_two` = null | Unit |
| P1-11 | `cuisines` empty or null | Keep row; cuisine list empty / marked unknown — still eligible when user omits cuisine | Unit |
| P1-12 | `cuisines` = `North Indian, , Chinese` | Tokens trimmed; empty segments dropped → `["North Indian", "Chinese"]` | Unit |
| P1-13 | Mojibake in name (e.g. `Ã©`) | Cheap fixes applied where defined; name stripped | Unit |
| P1-14 | `online_order` / `book_table` = `Yes` / `No` / unexpected | `Yes` → true; everything else → false (or null policy documented) | Unit |
| P1-15 | `dish_liked` longer than 180 chars | Truncated at ingest to 180 | Unit |
| P1-16 | Missing / blank `name` | Row dropped | Unit |
| P1-17 | Whitespace-only name | Treated as no name → dropped | Unit |
| P1-18 | `votes` missing | Default `0` | Unit |
| P1-19 | Negative or absurd `votes` | Coerce safely (e.g. floor at 0) or keep as-is if source is trusted — document choice; ingest must not crash | Unit |

### Dedup & identity

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P1-20 | Same name+address, different `listed_in(type)` / `listed_in(city)` | Collapsed to one row; keep highest votes, then highest rating | Unit |
| P1-21 | Same name, different address | Two distinct rows (different ids) | Unit |
| P1-22 | Name/address differ only by case or trailing space | Normalized for dedupe and id hash → one row | Unit |
| P1-23 | Tie on votes and rating among duplicates | Deterministic pick (document rule, e.g. first after stable sort) | Unit |
| P1-24 | Id stability across re-ingest | Same name+address → same `id` | Unit |
| P1-25 | Hash collision (theoretical) | Extremely unlikely; if detected in tests with fixtures, ids must remain unique in parquet | Unit |

### Meta & output

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P1-26 | All rows dropped (corrupt fixture) | Fail or write empty with loud warning; `meta.json` reflects zero — API later fails health | Manual / unit |
| P1-27 | Null rates for rating/cost very high | Still succeed; rates logged in `meta.json` | Manual |
| P1-28 | Locations look like other cities (“Delhi”) in brief but not in data | Catalog only has Bangalore neighborhoods; document constraint | Manual |

---

## Phase 2 — Catalog and hard filters

### Preference validation

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P2-01 | Missing `location` | Reject (400 at API; validation error in parser) | Unit |
| P2-02 | Missing `budget` | Reject | Unit |
| P2-03 | `budget` not in `low` / `medium` / `high` | Reject | Unit |
| P2-04 | `budget` wrong case (`LOW`) | Normalize or reject consistently — prefer case-insensitive accept then normalize | Unit |
| P2-05 | Unknown location (`Delhi`, `Mumbai`) | Reject; message that catalog is Bangalore neighborhoods (not a guessed other-city list) | Unit |
| P2-06 | Location with prefix match (e.g. `Bana` → Banashankari) | Optional closest-prefix suggestions only when simple prefix match exists; else Bangalore-only message | Unit |
| P2-07 | Location wrong case / extra spaces (` banashankari `) | Trim + case-fold → accepted if known | Unit |
| P2-08 | Location equals a `listed_in_city` value but not `location` | Valid preference; filter matches either field | Unit |
| P2-09 | `cuisine` empty / omitted | No cuisine filter | Unit |
| P2-10 | `cuisine` with spaces / case (` north indian `) | Case-insensitive substring match on tokens | Unit |
| P2-11 | `min_rating` omitted | Default `0` | Unit |
| P2-12 | `min_rating` &lt; 0 or &gt; 5 | Reject | Unit |
| P2-13 | `min_rating` as string `"4.0"` | Coerce if using JSON number schema; reject invalid types | Unit |
| P2-14 | `notes` exactly 500 characters | Accepted | Unit |
| P2-15 | `notes` 501+ characters | Reject | Unit |
| P2-16 | `notes` with prompt-injection text | Still only soft context; never used as hard filter; bound length | Unit |
| P2-17 | `notes` empty string | Treated as no soft prefs | Unit |

### Retrieval filters

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P2-18 | Location `Banashankari` | Does **not** return every Bangalore restaurant — exact neighborhood / listed_in_city match only | Unit |
| P2-19 | Cuisine `Indian` vs token `North Indian` | Match (substring) | Unit |
| P2-20 | Cuisine `Italian` vs token `Pizza` only | No match unless Italian appears | Unit |
| P2-21 | Cost exactly `400` + budget `low` | Included (≤ 400) | Unit |
| P2-22 | Cost `401` + budget `low` | Excluded | Unit |
| P2-23 | Cost `401` + budget `medium` | Included | Unit |
| P2-24 | Cost `800` + budget `medium` | Included | Unit |
| P2-25 | Cost `801` + budget `medium` | Excluded | Unit |
| P2-26 | Cost `801` + budget `high` | Included | Unit |
| P2-27 | `cost_for_two` null + any budget set | Excluded | Unit |
| P2-28 | `rating` null + `min_rating` = 0 | Eligible | Unit |
| P2-29 | `rating` null + `min_rating` &gt; 0 | Excluded | Unit |
| P2-30 | `rating` exactly equal to `min_rating` | Included (`>=`) | Unit |
| P2-31 | All four filters AND — one fails | Row out | Unit |
| P2-32 | Zero rows after filters | Empty list; caller can build `relax` hint (drop cuisine / lower rating / widen budget) — **do not** silently widen | Unit |
| P2-33 | Custom budget env limits (`BUDGET_LOW_MAX` changed) | Bands follow config | Unit |
| P2-34 | Catalog `get(id)` unknown id | Returns `None` | Unit |
| P2-35 | Facets: duplicate cuisine tokens across rows | Distinct sorted unique list | Unit |
| P2-36 | Facets: location union of `location` + `listed_in_city` | Sorted unique union | Unit |

### Heuristic ranking

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P2-37 | Null rating in shortlist (`min_rating` = 0) | `rating_or_zero` = 0 for score only | Unit |
| P2-38 | Votes = 0 | `ln(1+0)` = 0; score still defined | Unit |
| P2-39 | More than 15 survivors | Keep top `CANDIDATE_LIMIT` (15) only | Unit |
| P2-40 | Fewer than 15 survivors | Return all | Unit |
| P2-41 | Exact score ties | Break by votes, then name — deterministic | Unit |
| P2-42 | Notes mention delivery + `online_order` true | +0.05 boost | Unit |
| P2-43 | Notes mention delivery + `online_order` false | No delivery boost | Unit |
| P2-44 | Notes mention booking/family + `book_table` true | +0.05 boost | Unit |
| P2-45 | Cuisine token hits partial | +0.15 × hits as specified | Unit |
| P2-46 | `CANDIDATE_LIMIT` / `RESULT_LIMIT` overridden via env | Limits respected | Unit |

---

## Phase 3 — Recommendation API (heuristic)

### Startup & health

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P3-01 | Parquet missing at startup | Process fails fast; `/health` never reports ok | API / manual |
| P3-02 | Parquet corrupt / unreadable | Fail fast with clear error | Manual |
| P3-03 | `GET /health` with LLM key unset | `200`, `llm_configured: false`, restaurant count &gt; 0 | API |
| P3-04 | `GET /health` with LLM key set | `llm_configured: true` | API |
| P3-05 | Parquet deleted after start | Prefer 503 on recommend if reload/detect fails; v1 may keep stale memory — document behavior | Manual |

### Facets

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P3-06 | `GET /catalog/facets` | `city: "Bangalore"`; locations/cuisines ⊆ cleaned catalog; budgets = low/medium/high | API |
| P3-07 | Empty cuisine list in catalog (fixture) | Returns empty `cuisines` array, not error | API / unit |

### `POST /recommendations`

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P3-08 | Valid prefs, matches exist | `200`, `source: "heuristic"`, ≤5 cards, `explanation` null, catalog fields present | API |
| P3-09 | Valid prefs, zero matches | `200` (not 404), `recommendations: []`, `candidate_count: 0`, `relax` hint naming active filters | API |
| P3-10 | Unknown location | `400`, no ranking work beyond validation | API |
| P3-11 | Missing required fields | `400` | API |
| P3-12 | `min_rating` out of range | `400` | API |
| P3-13 | Notes over 500 chars | `400` | API |
| P3-14 | Extra unknown JSON fields | Ignore or reject per schema policy — document; prefer ignore via Pydantic | API |
| P3-15 | Wrong content type / empty body | `422`/`400` | API |
| P3-16 | Exactly one match | One recommendation card | API |
| P3-17 | Many matches | `candidate_count` = survivors; body returns ≤ `RESULT_LIMIT` | API |
| P3-18 | `applied_filters` for medium budget | Includes `cost_min`/`cost_max` (401–800); high band has `cost_max` null | API |
| P3-19 | Concurrent requests (demo scale) | No cross-request preference leakage; same catalog | Manual |
| P3-20 | Very large notes at limit | Accepted; does not hang filter path | API |

---

## Phase 4 — LLM recommendation engine

### Provider & transport

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P4-01 | `LLM_API_KEY` unset | Skip LLM; heuristic top 5; `source: "heuristic"`; notice set | API |
| P4-02 | Invalid API key / 401 | After failure path → heuristic + notice; HTTP still 200 for recommend | API / mock |
| P4-03 | Provider 429 | One retry, then fallback heuristic + notice | Unit / mock |
| P4-04 | Provider 5xx | One retry, then fallback | Unit / mock |
| P4-05 | Timeout (&gt; 30s) | Fallback heuristic + notice; no hang forever | Unit / mock |
| P4-06 | Network DNS failure | Fallback heuristic + notice | Mock / manual |
| P4-07 | Wrong `LLM_BASE_URL` / model id | Fallback; log reason without leaking key | Manual |
| P4-08 | Provider without `response_format: json_object` | Still parse JSON from content | Unit / mock |

### Model output shape

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P4-09 | Valid JSON matching schema | Parse; join catalog; `source: "llm"` | Unit |
| P4-10 | JSON wrapped in markdown fence | Strip one fence; parse | Unit |
| P4-11 | Truncated / invalid JSON | Fallback heuristic | Unit |
| P4-12 | JSON missing `recommendations` | Fallback | Unit |
| P4-13 | Empty `recommendations` array | Fallback (fewer than one valid id) | Unit |
| P4-14 | `restaurant_id` not in candidate set | Drop that item | Unit |
| P4-15 | All ids unknown | Fallback heuristic | Unit |
| P4-16 | Duplicate ids in model output | Keep first occurrence | Unit |
| P4-17 | More than 5 recommendations | Keep first 5 unique after rank sort | Unit |
| P4-18 | Rank values missing / non-numeric / ties | Sort defensively; stable unique ids ≤5 | Unit |
| P4-19 | Model invents name/rating/cost in prose | Card facts still from catalog join by id — never from free text | Unit / API |
| P4-20 | Model returns ids but wrong order vs `rank` | Order by `rank` field | Unit |
| P4-21 | `summary` missing | Treat as empty string | Unit |
| P4-22 | `explanation` empty | Allow empty or fallback policy — prefer keep card with empty explanation rather than inventing text | Unit |
| P4-23 | Extra keys in model JSON | Ignore extras; validate required fields | Unit |
| P4-24 | Non-JSON content (plain prose) | Fallback | Unit |

### Prompt & safety

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P4-25 | Notes ask for restaurants outside candidate list | Model instructed to use candidates only; parser drops foreign ids | Unit / manual |
| P4-26 | Notes request unverifiable prefs (e.g. “romantic rooftop”) | Explanation may say catalog does not confirm; still no invented hard facts | Manual |
| P4-27 | Candidate payload includes `dish_liked` near 180 chars | Prompt stays bounded; no `reviews_list` | Unit / manual |
| P4-28 | Zero candidates before LLM | Do **not** call LLM; empty response + `relax` | API |
| P4-29 | Logging on LLM error | Status/timeout/parse reason only; no API key; truncate body | Manual / review |
| P4-30 | Temperature / token limits | Use 0.2 and ~800 max tokens as configured | Config review |

### Fallback contract

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P4-31 | Any LLM failure with candidates &gt; 0 | Heuristic top ≤5; `explanation` null; `summary` empty; `source: "heuristic"`; `notice` explains LLM unavailable | API |
| P4-32 | Partial parse (2 valid of 5) | Prefer returning the 2 valid LLM items if ≥1 valid id; only full fallback when &lt;1 valid — per architecture step 6 | Unit |

---

## Phase 5 — Web UI

### Load & configuration

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P5-01 | API down on page load | Clear error; facets not silently empty without message | UI |
| P5-02 | Facets request 500/timeout | Show error; do not crash Streamlit | UI |
| P5-03 | Wrong API base URL | Connection error message with hint to check URL | UI |
| P5-04 | Facets return huge location list | Dropdown remains usable (searchable if needed) | UI |
| P5-05 | UI imports retriever/catalog directly | Must not — HTTP client only (architecture invariant) | Code review |

### Form input

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P5-06 | Submit with no location | Blocked client-side and/or show API 400 clearly | UI |
| P5-07 | Cuisine = “Any” / empty | Omit cuisine or send null/empty — no hard cuisine filter | UI |
| P5-08 | Min rating slider at 0 and 5 | Sends 0.0 / 5.0 correctly (step 0.1) | UI |
| P5-09 | Notes over 500 chars | Cap or warn before submit to match API | UI |
| P5-10 | Rapid double-submit | Loading state prevents duplicate confusing results (best effort) | UI |
| P5-11 | Special characters in notes | Sent as-is; displayed safely (no HTML injection in Streamlit text) | UI |

### Results rendering

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P5-12 | `source: "llm"` with summary | Summary line + cards with explanations | UI |
| P5-13 | `source: "heuristic"` | Banner/notice visible; explanations absent/null handled | UI |
| P5-14 | Empty recommendations + `relax` | Empty state quotes filters and relax hint | UI |
| P5-15 | API 400 validation error | Human-readable message (unknown location, etc.) | UI |
| P5-16 | Long restaurant name / many cuisines | Card layout does not break; text wraps | UI |
| P5-17 | Null rating or cost on a card (if ever returned) | Display “N/A” or omit — no crash | UI |
| P5-18 | Loading while LLM in flight | Spinner/disabled submit; no stale cards mixed without refresh | UI |
| P5-19 | Zero votes | Show 0 or hide votes cleanly | UI |
| P5-20 | User changes filters after a result | New submit replaces previous results | UI |

---

## Phase 6 — End-to-end polish & verification

| ID | Scenario | Expected behavior | Test via |
| --- | --- | --- | --- |
| P6-01 | Fresh clone, no parquet | README says run ingest first; API fails fast until ingest | Manual |
| P6-02 | Fresh clone, no `.env` | Heuristic path works; README documents optional LLM vars | Manual |
| P6-03 | API on :8000, UI on Streamlit port | CORS allows Streamlit origin if browser calls cross-origin; or UI server-side fetch avoids CORS — document chosen approach | Manual |
| P6-04 | Logs contain API key or full prompts | Must not; only filters, counts, latency, truncated errors | Review |
| P6-05 | Banashankari + cuisine + budget + rating happy path | Known matching cafe appears | Manual |
| P6-06 | Same path with `min_rating` above row rating | That restaurant disappears | Manual |
| P6-07 | Non-neighborhood city in API | 400 | Manual |
| P6-08 | LLM on then key removed / provider killed mid-demo | Next request falls back with notice | Manual |
| P6-09 | Card rating/cost vs parquet row | Always identical for each `id` | Manual / script |
| P6-10 | Facet value not in catalog | Never appears in dropdowns | Manual |
| P6-11 | Problem-statement “Delhi” example | Empty/400 — catalog is Bangalore-only; README explains constraint | Manual |
| P6-12 | Re-ingest after dataset update | API restart picks up new parquet; counts in health/meta match | Manual |
| P6-13 | Unit tests in CI without network/LLM | Cleaning, retrieve, rank, parse tests pass offline | CI |
| P6-14 | Demo with two terminals | Documented commands start API + UI successfully | Manual |

---

## Cross-phase matrix (quick reference)

| Concern | Phases | Hard rule |
| --- | --- | --- |
| Hallucinated rating/cost | 4, 5, 6 | Always join catalog by id |
| Full 51k rows to LLM | 2, 4 | Filter first; ≤15 candidates |
| Reviews in prompt/store | 1, 4 | Never in serving parquet or prompt |
| Silently widening filters | 2, 3 | Return empty + `relax` instead |
| LLM outage | 3, 4, 5 | Heuristic list + notice; still HTTP 200 |
| Multi-city expectations | 1–6 | Bangalore neighborhoods only |
| Secrets | 0, 4, 6 | Env only; never commit or log |

---

## Suggested test priority

Implement tests first for cases that protect architecture invariants:

1. **P1** rating/cost/cuisine clean + dedupe  
2. **P2** budget edges (400/401/800/801), null rating + min_rating, location exactness  
3. **P4** fenced JSON, unknown id, duplicate id, fallback on invalid JSON  
4. **P3** empty matches → 200 + `relax`; bad location → 400  
5. **P5/P6** heuristic banner, empty state, fact join verification manually
