# Zomato Reco

AI-powered restaurant recommendations for **Bangalore neighborhoods** only. The app filters a cleaned Zomato catalog by hard preferences (location, budget, cuisine, minimum rating), shortlists up to 15 candidates, then uses xAI Grok to rank and explain up to 5 picks. Structured facts (name, rating, cost) always come from the catalog join — never from free-form model text.

If no xAI API key is set (or the model fails), the same request still returns a heuristically ranked list with a clear notice.

## Dataset constraint

The Hugging Face source ([ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation)) is a Bangalore dump. Location means a neighborhood or listing area (e.g. Banashankari, Indiranagar), not another city. Non-neighborhood city names return HTTP 400.

**Catalog size (last ingest):** 12,494 unique restaurants after dedupe (from 51,717 raw rows). See `data/meta.json` after you run ingest.

## Setup

```bash
python -m venv .venv
# Windows
.\.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

pip install -e ".[ingest,ui,dev]"
cp .env.example .env
# Optional: set LLM_API_KEY in .env (xAI key from https://console.x.ai) for Grok ranking/explanations
```

## Ingest (once)

```bash
python -m zomato_reco.ingest
```

Writes `data/restaurants.parquet` and `data/meta.json`. The parquet is committed so deployments can bundle it; re-run ingest and recommit when the catalog changes.

## Demo script (two terminals)

**Terminal 1 — API**

```bash
uvicorn zomato_reco.main:app --reload --port 8000
```

**Terminal 2 — UI**

```bash
streamlit run ui/app.py
```

Open the Streamlit URL (usually http://localhost:8501). The UI talks to `API_BASE_URL` (default `http://127.0.0.1:8000`).

CORS is not required: Streamlit calls the API from its Python process, not the browser.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `ZOMATO_DATA_PATH` | Path to `restaurants.parquet` (default `data/restaurants.parquet`) |
| `LLM_BASE_URL` | xAI OpenAI-compatible URL (`https://api.x.ai/v1`); any OpenAI-compatible provider works |
| `LLM_API_KEY` | xAI API key (`xai-…`); leave empty for heuristic-only |
| `LLM_MODEL` | Default `grok-4.20-0309-non-reasoning` |
| `CANDIDATE_LIMIT` | Shortlist size (default 15) |
| `RESULT_LIMIT` | Cards returned (default 5) |
| `BUDGET_LOW_MAX` / `BUDGET_MEDIUM_MAX` | Cost-for-two band edges (400 / 800) |
| `API_HOST` / `API_PORT` | Bind defaults |
| `API_BASE_URL` | Streamlit → API base URL |

Copy `.env.example` → `.env`. Never commit real keys.

## Example request

```bash
curl -s http://127.0.0.1:8000/health

curl -s -X POST http://127.0.0.1:8000/recommendations \
  -H "Content-Type: application/json" \
  -d "{\"location\":\"Banashankari\",\"budget\":\"medium\",\"cuisine\":\"Italian\",\"min_rating\":4.0,\"notes\":\"family friendly\"}"
```

Measured locally after Phase 6 polish: warm **heuristic** path ~5 ms; the same Banashankari + Italian + medium request with an LLM returned in ~2.4 s (`source: llm`; measured with the earlier Groq setup). Latency is dominated by the model when configured.

OpenAPI docs: http://127.0.0.1:8000/docs

## Deploy (Vercel)

The repo deploys to Vercel as a static frontend (`public/index.html`) plus a FastAPI serverless function (`api/index.py`) under `/api/*` on the same origin. See [deployment_plan.md](deployment_plan.md) for details.

1. Commit `data/restaurants.parquet` and push to GitHub.
2. Import the repo in Vercel with framework preset **Other** (no build command).
3. Set `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in **Settings → Environment Variables**.
4. Deploy, then check `https://<project>.vercel.app/api/health`.

Vercel installs only the API runtime dependencies from `requirements.txt`. To preview locally: `vercel dev`.

The Streamlit UI can be hosted separately on Streamlit Community Cloud (`ui/app.py`, dependencies in `ui/requirements.txt`) with the secret `API_BASE_URL = "https://<project>.vercel.app/api"`.

## Tests

```bash
pytest -q
```

With the API running, optionally re-check the architecture verification checklist:

```bash
python scripts/verify_e2e.py
```

Unit tests cover cleaning, filters, ranking, and LLM response parsing without a live model.

## Project layout

See [architecture.md](architecture.md) and [implementation-plan.md](implementation-plan.md) for design and phase history. Out of scope: live Zomato APIs, bookings, accounts, vector search over reviews, multi-city catalogs.
