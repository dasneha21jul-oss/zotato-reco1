# Deployment Plan — Vercel

How to deploy Zomato Reco (FastAPI API + UI) on [Vercel](https://vercel.com/).

## 1. Constraints that shape the plan

| Component | Runs on Vercel? | Why |
| --- | --- | --- |
| FastAPI API (`src/zomato_reco/main.py`) | Yes | Vercel's Python runtime serves ASGI apps as serverless functions. |
| Streamlit UI (`ui/app.py`) | **No** | Streamlit needs a long-running server with WebSockets; Vercel functions are short-lived and request/response only. |
| Catalog (`data/restaurants.parquet`, ~600 KB) | Yes, if bundled | It is gitignored today, so Vercel's build will not see it unless we commit it or generate it at build time. |
| Ingest (`zomato_reco.ingest`) | Not at runtime | Pulls the Hugging Face dataset via `datasets`; too slow/heavy for a function. Run once locally. |

**Chosen architecture**

```
Browser ──► Vercel
            ├── /            static frontend (public/index.html, from stitch_zomato_reco_ai_explorer/code.html)
            └── /api/*       FastAPI serverless function (api/index.py → zomato_reco.main:app)
                              └── reads bundled data/restaurants.parquet, calls xAI Grok
```

Frontend and API share one origin, so no CORS is needed.

**Alternative for the existing Streamlit UI:** deploy only the API on Vercel, and host `ui/app.py` on [Streamlit Community Cloud](https://share.streamlit.io/) with `API_BASE_URL=https://<project>.vercel.app/api` (see section 7).

## 2. Code changes before deploying

### 2.1 Commit the catalog parquet

Edit `.gitignore` so the cleaned catalog ships with the repo (it is small and contains only public dataset fields):

```gitignore
# Data artifacts (keep folder via data/.gitkeep)
data/meta.json
!data/.gitkeep
!data/restaurants.parquet
```

Then `git add -f data/restaurants.parquet`. Re-run ingest and recommit whenever the catalog changes.

### 2.2 Add the Vercel entrypoint `api/index.py`

The package uses a `src/` layout, so put `src` on the path and re-export the app:

```python
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from zomato_reco.main import create_app  # noqa: E402

app = create_app()
app.root_path = "/api"
```

Using `root_path="/api"` keeps the existing routes (`/health`, `/catalog/facets`, `/recommendations`) unchanged while they are served under `/api/...`, and makes `/api/docs` work.

### 2.3 Make the catalog path independent of the working directory

`Settings.zomato_data_path` defaults to the relative path `data/restaurants.parquet`. Set it explicitly in Vercel (section 4) to `data/restaurants.parquet` and verify the function's working directory is the project root; if `/api/health` reports a missing parquet, resolve it relative to the repo instead, e.g. in `config.py`:

```python
ROOT = Path(__file__).resolve().parents[2]
zomato_data_path: Path = ROOT / "data" / "restaurants.parquet"
```

### 2.4 Load the catalog lazily (cold-start safety)

The catalog is loaded in the FastAPI `lifespan` hook. If lifespan events do not fire reliably in the serverless runtime, requests will fail with a missing `app.state.catalog`. Safer pattern: add a small helper that loads on first use and caches it on `app.state`, and call it from each route instead of reading `request.app.state.catalog` directly. Keep `create_app(catalog=...)` working so tests still pass.

### 2.5 Slim runtime dependencies — `requirements.txt`

`pyproject.toml` includes ingest/UI-only packages (`datasets`, `streamlit`, `pyarrow`, `uvicorn`) that bloat the function bundle and risk the size limit. Add a runtime-only `requirements.txt` at the repo root (Vercel uses it for Python functions):

```text
fastapi>=0.115.0
polars>=1.0.0
openai>=1.40.0
pydantic-settings>=2.4.0
python-dotenv>=1.0.0
httpx>=0.27.0
```

Polars reads parquet natively, so `pyarrow` is not needed by the API. Keep `pyproject.toml` as-is for local development.

### 2.6 Static frontend `public/index.html`

Start from `stitch_zomato_reco_ai_explorer/code.html` and wire it to the API with same-origin `fetch`:

- On load: `GET /api/catalog/facets` → populate location and cuisine dropdowns, budgets.
- On submit: `POST /api/recommendations` with the same JSON body the Streamlit UI sends (`PreferenceRequest` in `schemas.py`).
- Render `recommendations[]` cards, `summary`, `notice` (heuristic fallback banner), and `relax` hints when no results.
- Show `detail` from HTTP 400 responses as a form error.

Tailwind is loaded from CDN in the mockup, so no build step is required.

### 2.7 Add `vercel.json`

The project uses [Vercel Services](https://vercel.com/docs/services): one Vercel project, two services, one domain.

```json
{
  "services": {
    "api": {
      "root": ".",
      "framework": "fastapi",
      "entrypoint": "api/index.py",
      "functions": {
        "api/index.py": {
          "maxDuration": 30,
          "includeFiles": "{src/**,data/restaurants.parquet}"
        }
      }
    },
    "web": { "root": "public/" }
  },
  "rewrites": [
    { "source": "/api/(.*)", "destination": { "service": "api" } },
    { "source": "/(.*)", "destination": { "service": "web" } }
  ]
}
```

- `/api/*` goes to the FastAPI service; it receives the original `/api/...` path, which `root_path="/api"` maps onto the existing routes.
- Everything else goes to the static `web` service (`public/index.html`), which calls `/api/*` same-origin.
- `includeFiles` bundles the package source and the parquet into the function; `maxDuration: 30` gives the LLM call headroom.
- No service bindings: neither service calls the other server-side.

### 2.8 Add `.vercelignore`

Keep uploads small and secrets out:

```text
.venv/
.env
.pytest_cache/
tests/
ui/
stitch_zomato_reco_ai_explorer/
*.md
!README.md
```

## 3. Local verification before pushing

```bash
pytest
npm i -g vercel        # once
vercel login           # once
vercel dev             # serves public/ + api/ like production on http://localhost:3000
```

Check:

1. `http://localhost:3000/api/health` → `{"status":"ok","restaurants":12494,...}`
2. `http://localhost:3000/api/docs` loads.
3. The frontend at `/` loads facets and returns recommendations.
4. With `LLM_API_KEY` unset, responses have `source: "heuristic"` and the notice banner shows.

## 4. Vercel project setup

1. Push the repo to GitHub (`https://github.com/dasneha21jul-oss/zotato-reco1`).
2. In Vercel: **Add New → Project → Import** the repo.
3. Framework preset: **Other**. Root directory: repo root. No build command; output directory left default.
4. **Settings → Environment Variables** (Production and Preview):

| Variable | Value |
| --- | --- |
| `LLM_API_KEY` | xAI API key, `xai-…` (secret — never commit) |
| `LLM_BASE_URL` | `https://api.x.ai/v1` |
| `LLM_MODEL` | `grok-4.20-0309-non-reasoning` |
| `ZOMATO_DATA_PATH` | `data/restaurants.parquet` |
| `CANDIDATE_LIMIT` | `15` |
| `RESULT_LIMIT` | `5` |
| `BUDGET_LOW_MAX` | `400` |
| `BUDGET_MEDIUM_MAX` | `800` |

`API_HOST`, `API_PORT`, and `API_BASE_URL` are not used on Vercel.

5. **Settings → Functions**: pick a region close to users (e.g. Mumbai `bom1`) for lower latency.
6. Deploy. Every push to `main` deploys to production; other branches get preview URLs.

## 5. Post-deploy smoke test

```bash
curl https://<project>.vercel.app/api/health
curl -X POST https://<project>.vercel.app/api/recommendations \
  -H "Content-Type: application/json" \
  -d '{"location":"Indiranagar","budget":"medium","cuisine":"North Indian","min_rating":4.0}'
```

Expect HTTP 200, `restaurants` ≈ 12,494, and `source: "llm"` when the key is set. A city name other than a Bangalore neighborhood should return HTTP 400. Adjust the request body to match `PreferenceRequest` if field names differ.

## 6. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Function bundle too large (polars is big) | Slim `requirements.txt` (2.5), `.vercelignore` (2.8). If still too large, swap polars for plain `pyarrow`/JSON catalog. |
| Cold starts (~1–3 s: import polars + load parquet) | Lazy load + cache in module scope (2.4); catalog is small. |
| xAI latency or rate limits | `maxDuration: 30`; existing heuristic fallback returns results with a notice. |
| Parquet missing in bundle | `includeFiles` in `vercel.json`; `/api/health` confirms the restaurant count. |
| Secret leakage | Key only in Vercel env vars; `.env` is gitignored and in `.vercelignore`; API never logs keys. |
| Stale catalog | Re-run `python -m zomato_reco.ingest` locally, commit the new parquet, push. |

## 7. Option B — keep the Streamlit UI (Streamlit Community Cloud)

1. Deploy the API on Vercel as above (frontend in `public/` optional).
2. On [share.streamlit.io](https://share.streamlit.io/), create an app from the same repo with main file `ui/app.py`.
3. In the app's **Secrets**, set `API_BASE_URL = "https://<project>.vercel.app/api"`.
4. Streamlit calls the API server-side via `httpx`, so CORS is still not required.

## 8. Checklist

- [x] `.gitignore` updated (commit `data/restaurants.parquet`)
- [x] `api/index.py` added
- [x] Catalog path resolved independent of working directory
- [x] Lazy catalog loading in place; `pytest` passes
- [x] Runtime `requirements.txt` added (ingest/UI deps moved to `pyproject.toml` extras; `ui/requirements.txt` for Streamlit Cloud)
- [x] `public/index.html` wired to `/api/*`
- [x] `vercel.json` and `.vercelignore` added
- [ ] `vercel dev` smoke test passes
- [ ] Repo imported in Vercel, env vars set, region chosen
- [ ] Production smoke test passes
