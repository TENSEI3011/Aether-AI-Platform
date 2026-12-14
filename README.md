# Aether AI — Ask your data questions in plain English

Upload a CSV or Excel file and ask questions by typing or speaking, for example *"total revenue by region"*, *"top 5 products by profit"* or *"which cities have AQI above 200?"*. Aether AI turns the question into pandas code with an LLM (Groq's `gpt-oss-120b`, with Google Gemini as an optional backup), checks the code against a strict allowlist, runs it in a sandbox, and returns a chart, a table and plain-English insights. Built-in ML tools add anomaly detection, clustering and time-series forecasting.

**Live demo:** <https://aether-frontend-f0tf.onrender.com>. Click **"Try the live demo"**. No sign-up is needed: it opens a guest account with a sample retail dataset already loaded. The app runs on Render's free tier, so the first request after a quiet spell can take up to a minute while the server wakes up.

[![CI](https://github.com/TENSEI3011/Aether-AI-Platform/actions/workflows/ci.yml/badge.svg)](https://github.com/TENSEI3011/Aether-AI-Platform/actions/workflows/ci.yml)
![Tests](https://img.shields.io/badge/tests-491%20passing-brightgreen)
![Python](https://img.shields.io/badge/python-3.12-blue)
![React](https://img.shields.io/badge/react-19-61dafb)

[![Ask AI on the live demo: "Show the monthly revenue trend" answered with the generated pandas code, a line chart and AI-written insights](docs/screenshots/ask-ai.png)](https://aether-frontend-f0tf.onrender.com)

---

## Features

| | |
|---|---|
| **Natural-language analytics** | Questions become pandas code (LLM via Groq or Gemini), then a chart, a data table and written insights. Follow-up questions keep conversational context ("now only for the West region"). |
| **Voice input** | Uses browser speech recognition where available. Otherwise the server transcribes audio with Whisper (local or hosted on Groq), Gemini or Google STT. |
| **Safe code execution** | LLM output never runs directly. An AST allowlist validator plus a restricted-builtins sandbox block imports, file and network I/O, dunder access and string-dispatched methods (details below). |
| **Anomaly detection** | Isolation Forest across all meaningful numeric columns, falling back to z-scores. Row-ID columns are excluded automatically. |
| **Clustering** | K-Means with elbow-method selection of *k*, PCA for wide data, and per-cluster profiles. |
| **Forecasting** | Resamples to daily, weekly or monthly totals or averages, then fits Prophet (if installed) or a linear trend with confidence bands. |
| **Dashboard** | Pin any answer to a personal dashboard. |
| **One-click demo** | Guest accounts with sample datasets, removed automatically after 24 h. |
| **Resilient AI layer** | Fails over across two providers (Groq, then Gemini) and several models each, tracks per-model quotas, honours `retry-after` on HTTP 429, stops using a provider whose key is rejected, and caches responses. If every model is unavailable, a rule-based engine still answers common questions. |

## Screenshots

All screenshots come from the [live demo](https://aether-frontend-f0tf.onrender.com), using a guest account and the sample retail dataset.

| **Dashboard**: pinned answers, each with its chart and insights | **Forecasting**: weekly revenue projected 12 weeks ahead |
|:---:|:---:|
| <img src="docs/screenshots/dashboard.png" alt="Dashboard with usage stats and pinned answers: a monthly revenue line chart and a top-5 products pie chart" width="100%"> | <img src="docs/screenshots/forecast.png" alt="Time-series forecast of weekly revenue with the forecast continuing past the last actual week" width="100%"> |
| **Anomaly detection**: Isolation Forest flags unusual rows | **Clustering**: K-Means chooses *k* with the elbow method |
| <img src="docs/screenshots/anomalies.png" alt="Anomaly detection results: 161 of 3,212 rows flagged, with column statistics and the flagged rows" width="100%"> | <img src="docs/screenshots/clustering.png" alt="K-Means clustering results: optimal k of 5, cluster sizes and the elbow curve" width="100%"> |
| **Sign-in**: one click opens a guest demo | **Mobile**: the same answers on a phone |
| <img src="docs/screenshots/login.png" alt="Sign-in page with the Try the live demo button" width="100%"> | <img src="docs/screenshots/mobile.png" alt="Ask AI answer on a phone-sized screen: a revenue-by-region pie chart" width="260"> |

## Architecture

```mermaid
flowchart LR
    U[Browser<br/>React 19 + Recharts] -->|HTTPS / JWT| API

    subgraph Container["Single Docker container"]
        API[FastAPI] --> Static[Built React app]
        API --> Pipe
        subgraph Pipe["Query pipeline"]
            direction TB
            P1[Prompt + schema + history] --> P2[LLM router<br/>multi-provider failover]
            P2 --> P3[AST validator<br/>allowlist]
            P3 --> P4[Sandboxed executor<br/>restricted builtins]
            P4 --> P5[Chart selector + insights]
            P4 -. "invalid / runtime error → self-correction retry" .-> P2
        end
        API --> ML[Isolation Forest · K-Means · Forecast]
    end

    API --> DB[(PostgreSQL / Neon<br/>users · datasets · query log)]
    P2 --> G[Groq API · gpt-oss]
    P2 -.-> G2[Google Gemini API<br/>backup]
```

**Request flow for a question:**

1. The API loads the dataset from the database. An in-process LRU cache avoids re-parsing it on every request.
2. The prompt includes the column schema, sample values and the last few turns of the conversation.
3. The first healthy model (Groq, then Gemini) returns a short pandas expression.
4. The validator parses the expression into an AST. It rejects every node, name and attribute outside the allowlist, and checks that referenced columns exist.
5. If the code is rejected or fails at run time, the error is sent back to the model to correct it, with up to 3 attempts in total.
6. The code runs against a copy of the DataFrame, in a namespace that holds only `df`, `pd`, `np` and safe builtins.
7. The result is converted to JSON, a chart type is chosen from the result's shape, and insights are generated.

### Security model for LLM-generated code

| Threat | Mitigation |
|---|---|
| `import os`, `exec`, `open`, `__import__` | Import, def, loop, with and try nodes are rejected; builtins are replaced with a safe subset. |
| Sandbox escape via `().__class__.__mro__` | Any attribute starting with `_` is rejected, as is any string containing `__`. |
| File and network I/O through pandas (`pd.read_csv(url)`, `df.to_csv(path)`) | `read_*` is blocked; only an allowlist of in-memory `to_*` methods is permitted. |
| Indirect calls (`df.apply('to_pickle')`, `getattr`) | String dispatch to `apply`, `agg`, `pipe` and similar methods is checked, and `getattr` is not available. |
| `df.query()` / `df.eval()` string evaluation | Blocked outright. |
| Resource exhaustion (`10**10**10`, giant repeats) | Power and multiplication by large constants are rejected; code length is capped. |
| Abuse of the public demo | Sliding-window rate limits on auth, queries, uploads and demo sign-ups; upload size caps; per-user dataset limits. |
| Cross-user access | Every dataset lookup is scoped to its owner; tests cover reading, querying and deleting another user's data. |

The test suite includes more than 25 known sandbox-escape payloads.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 19, Vite 7, React Router 7, Recharts, Axios. Signed-in pages are code-split. |
| Backend | FastAPI, SQLAlchemy 2, Pydantic v2, pandas, NumPy |
| AI | Groq (`openai/gpt-oss-120b`, `gpt-oss-20b`, `whisper-large-v3-turbo`) over its OpenAI-compatible API with `httpx`; Google Gemini via `google-genai` as a backup |
| ML | scikit-learn (Isolation Forest, K-Means, PCA), optional Prophet |
| Auth | JWT (python-jose) and bcrypt |
| Data | PostgreSQL (Neon) in production, SQLite locally. Uploaded files are stored in the database, so the app stays stateless. |
| DevOps | Multi-stage Dockerfile, Render Blueprint, GitHub Actions (tests, build, container smoke test) |

## Run locally

**Prerequisites:** Python 3.12, Node 20+, and a free Groq API key from <https://console.groq.com/keys> (a Gemini key from <https://aistudio.google.com/apikey> also works, alone or as a backup). Without a key the app still runs and uses its rule-based engine.

```bash
git clone https://github.com/TENSEI3011/Aether-AI-Platform.git
cd Aether-AI-Platform
cp .env.example .env          # set GROQ_API_KEY; SECRET_KEY is auto-generated in development

# Backend  →  http://localhost:8000/docs
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn main:app --reload

# Frontend →  http://localhost:5173  (proxies /api to :8000)
cd ../frontend
npm ci
npm run dev
```

The optional extras are local Whisper speech-to-text, MiniLM embeddings for column matching, and Prophet. Install them with `pip install -r backend/requirements-ml.txt`. Every one of them has a built-in fallback.

**With Docker** (app plus PostgreSQL, the same layout as production):

```bash
docker compose up --build     # → http://localhost:8000
```

## Tests

```bash
cd backend
python -m pytest -q
```

491 tests cover:

- the data pipeline: encodings, delimiters, profiling and schema extraction;
- the ML services;
- the query validator, including the sandbox-escape payloads above;
- the executor and the API endpoints;
- auth, rate limiting and cross-user isolation;
- LLM failover across providers and models, using a mocked Groq HTTP transport and a fake Gemini client;
- prompt templates, visualization selection and end-to-end pipelines;
- architecture rules, for example that the service layer never imports the web framework.

The tests are hermetic: they make no network calls and need no API key.

## Deploy

The project deploys as one container to Render's free tier, with Neon's free PostgreSQL as the database. [DEPLOYMENT.md](DEPLOYMENT.md) has the full walkthrough, which takes about 10 minutes.

## Project structure

```
backend/
  api/            REST routes (datasets, queries, voice) + rate limiting
  auth/           JWT auth, registration, guest demo accounts
  core/           settings (pydantic-settings)
  database/       SQLAlchemy models + session
  llm/            LLM router: Groq + Gemini (failover, quotas, cache) + prompt templates
  services/       pipeline + ML: validator, executor, forecaster, clustering, …
  sample_data/    demo datasets (generated by scripts/generate_sample_data.py)
  tests/          pytest suite
frontend/
  src/pages/      Datasets, Ask AI, Dashboard, History, Anomalies, Clusters, Forecast
  src/context/    auth, selected-dataset and dashboard state
docs/screenshots/ README screenshots (taken from the live demo)
Dockerfile        multi-stage build (React → FastAPI static)
render.yaml       Render Blueprint
```

## Project documents

Design and academic material lives in [`docs/`](docs): the [project overview](docs/PROJECT_OVERVIEW.md), the [system architecture](docs/diagrams/system_architecture.png), [data-flow](docs/diagrams/dfd_level_1.png) and [activity](docs/diagrams/activity_diagram.png) diagrams, the [edge-case test plan](docs/EDGE_CASE_TESTING.md) and the [team contributions](docs/TEAM_CONTRIBUTIONS.md).

## License

Academic project. All rights reserved.
