# AISNA - AI Stock News Analyzer

## Project Description

AISNA (AI Stock News Analyzer) is an application that allows users to enter a stock ticker (e.g., AAPL, TSLA, NVDA) and receive:

- latest relevant news about the company
- an AI-generated summary
- sentiment analysis of the news
- a simple Buy / Hold / Sell recommendation tailored to the user's risk profile

The main AI workflow uses three specialized agents:

- **News Report Agent** — summarizes supplied news articles and analyzes sentiment in one OpenAI call, prioritizing higher-weight structural news and adjusting prompt instructions dynamically to the user's risk profile
- **News Importance Agent** — two-stage batch classifier (zero-cost intraday noise heuristics + single batch LLM call with tactical fallback) that assigns `structural` / `tactical` / `ephemeral` tiers and half-life decay weights to newly ingested articles
- **Portfolio Advisor Agent** — analyzes a multi-stock portfolio, assesses diversification and collective news sentiment, and returns strategic advisory notes

This project is developed as part of the Software Development Methods / Software Engineering laboratory course at the Faculty of Mathematics and Computer Science, University of Bucharest.

## Current Backend Features

- OpenAI-backed `NewsReportAgent`, `NewsImportanceAgent`, and `PortfolioAdvisorAgent`
- News provider abstraction (`news_providers.py`) with automatic fallback from Alpha Vantage to Yahoo Finance (`yfinance`) on rate limits or network errors
- Shared SQLite persistence (`database.py`) for incremental hash-deduplicated news caching, `portfolio_transactions`, and `analysis_archive`
- Exponential half-life time-decay scoring, active importance weighting in recommendations, background sync worker (`NewsCollectorService`), manual sync endpoint (`POST /api/v1/stocks/sync`), and stale cache pruning (`news_decay.py`)
- Risk profile support (Conservative / Balanced / Aggressive) — adjusts LLM prompt focus per user preference
- Simulated subscription plans (Free / Normal / Pro / Ultra) with a monthly AI analysis quota persisted in SQLite — **demo only**: no payment processor is called and no card data is stored (supplementary deliverable, see `DIRECTIE.md` C6)
- Deterministic Buy / Hold / Sell recommendation logic weighted by article `effective_weight`
- Evaluation workflow covering synthetic cases, risk profiles, importance/decay lifecycle, and a 45-article annotated real-news benchmark (C3 ≥ 80% accuracy, R2 citation integrity, C1 < 5s latency)
- FastAPI endpoints exposed under `/api/v1`

## System Architecture & UML Diagrams

This section describes the high-level architecture, module design, and workflow sequence of AISNA.

### 1. Component & Architecture Diagram
The diagram below illustrates the communication flow between the React Frontend (Pages, Components, and Storage Services synced with backend APIs), the FastAPI Backend (Endpoints, SQLite Repositories, News Collector/Decay Services, and AI Agents), and External APIs (Yahoo Finance, Alpha Vantage, and OpenAI):

```mermaid
graph TD
    subgraph Frontend ["React Frontend"]
        App[App.jsx] --> TopNavBar[TopNavBar.jsx]
        App --> Router[React Router]
        Router --> TerminalPage[Terminal.jsx]
        Router --> AnalysisPage[Analysis.jsx]
        Router --> ScreenerPage[Screener.jsx]
        Router --> PortfolioPage[Portfolio.jsx]
        Router --> SettingsPage[Settings.jsx]

        AnalysisPage --> StockChart[StockChart.jsx]

        TerminalPage --> stocksApi[stocksApi.js]
        AnalysisPage --> stocksApi
        ScreenerPage --> stocksApi
        AnalysisPage --> analysisApi[analysisApi.js]
        PortfolioPage --> analysisApi

        TerminalPage --> favoritesStorage[favoritesStorage.js]
        TerminalPage --> searchHistoryStorage[searchHistoryStorage.js]
        AnalysisPage --> analysisArchiveStorage[analysisArchiveStorage.js]
        PortfolioPage --> portfolioStorage[portfolioStorage.js]
        SettingsPage --> profileStorage[profileStorage.js]
        analysisArchiveStorage --> analysis_archive_ep[analysis_archive.py]
        portfolioStorage --> portfolio_crud_ep[portfolio_crud.py]
    end

    subgraph Backend ["FastAPI Backend"]
        main[main.py] --> api_router[api.py Router]
        main --> db[(SQLite aisna.db)]
        main --> news_collector[NewsCollectorService]

        api_router --> stocks_endpoints[stocks.py]
        api_router --> news_sync_ep[news_sync.py]
        api_router --> analysis_endpoints[analysis.py]
        api_router --> analysis_archive_ep
        api_router --> portfolio_endpoints[portfolio.py]
        api_router --> portfolio_crud_ep

        stocks_endpoints --> news_cache[news_cache.py]
        stocks_endpoints --> news_collector
        news_sync_ep --> news_collector
        news_cache --> news_repo[news_repository.py]
        news_cache --> news_decay[news_decay.py]
        news_collector --> news_repo
        news_collector --> news_decay
        news_collector --> news_importance_agent[NewsImportanceAgent]
        news_collector --> news_providers[news_providers.py]

        analysis_endpoints --> news_report_agent[NewsReportAgent]
        analysis_endpoints --> recommendations_service[recommendations.py]
        portfolio_endpoints --> portfolio_agent[PortfolioAdvisorAgent]

        news_repo --> db
        analysis_archive_ep --> persistence_repo[persistence_repository.py]
        portfolio_crud_ep --> persistence_repo
        persistence_repo --> db
    end

    subgraph External_APIs ["External APIs & Services"]
        news_providers --> alpha_vantage[Alpha Vantage API]
        news_providers --> yfinance["Yahoo Finance (yfinance)"]
        portfolio_agent --> yfinance
        stocks_endpoints --> yfinance
        news_report_agent --> openai_client[OpenAIResponsesClient]
        news_importance_agent --> openai_client
        portfolio_agent --> openai_client
        openai_client --> openai_api[OpenAI API]
    end

    classDef frontend fill:#3b82f6,stroke:#1d4ed8,color:#fff;
    classDef backend fill:#10b981,stroke:#047857,color:#fff;
    classDef external fill:#f59e0b,stroke:#d97706,color:#fff;

    class App,TopNavBar,Router,TerminalPage,AnalysisPage,PortfolioPage,SettingsPage,StockChart,stocksApi,analysisApi,favoritesStorage,searchHistoryStorage,analysisArchiveStorage,portfolioStorage,profileStorage frontend;
    class main,api_router,stocks_endpoints,news_sync_ep,analysis_endpoints,analysis_archive_ep,portfolio_endpoints,portfolio_crud_ep,news_cache,news_collector,news_repo,news_decay,persistence_repo,news_providers,news_report_agent,news_importance_agent,recommendations_service,portfolio_agent,openai_client,db backend;
    class alpha_vantage,yfinance,openai_api external;
```

### 2. Class & Interface Relationships
This diagram shows the main backend agents, client interfaces, and schemas:

```mermaid
classDiagram
    class BaseAgent {
        <<abstract>>
        +name: str
        +run(agent_input)*
    }

    class NewsReportAgent {
        +name: str = "news_report"
        +llm_client: LLMClient
        +__init__(llm_client: LLMClient)
        +run(agent_input: NewsReportRequest) NewsReportAgentResult
        -_filter_relevant_articles(symbol, articles)
    }

    class PortfolioAdvisorAgent {
        +name: str = "portfolio_advisor"
        +llm_client: LLMClient
        +__init__(llm_client: LLMClient)
        +run(agent_input: PortfolioReportRequest) PortfolioReportResult
    }

    class LLMClient {
        <<interface>>
        +generate_json(instructions, prompt, schema, schema_name)
    }

    class OpenAIResponsesClient {
        +client: AsyncOpenAI
        +model: str
        +__init__()
        +generate_json(instructions, prompt, schema, schema_name)
        -_make_schema_strict(schema)
    }

    class NewsReportRequest {
        +symbol: str
        +risk_profile: str
        +articles: List[NewsArticleForSummary]
    }

    class NewsReportAgentResult {
        +summary: NewsSummary
        +sentiment: NewsSentiment
    }

    class NewsReportResult {
        +summary: NewsSummary
        +sentiment: NewsSentiment
        +recommendation: Recommendation
    }

    class PortfolioReportRequest {
        +assets: List[PortfolioAsset]
    }

    class PortfolioReportResult {
        +diversification_score: int
        +sentiment_risk: str
        +summary: str
        +advisory_notes: List[str]
    }

    BaseAgent <|-- NewsReportAgent
    BaseAgent <|-- PortfolioAdvisorAgent
    LLMClient <|.. OpenAIResponsesClient
    NewsReportAgent --> LLMClient : uses
    PortfolioAdvisorAgent --> LLMClient : uses
    NewsReportAgent ..> NewsReportRequest : inputs
    NewsReportAgent ..> NewsReportAgentResult : outputs
    PortfolioAdvisorAgent ..> PortfolioReportRequest : inputs
    PortfolioAdvisorAgent ..> PortfolioReportResult : outputs
```

### 3. AI Analysis Sequence Workflow
This sequence diagram shows the step-by-step lifecycle of an AI stock report request (including SQLite cache/time-decay checks, Alpha Vantage + `yfinance` fallback, batch `NewsImportanceAgent` classification for new articles, weighted `NewsReportAgent` execution, and persistence):

```mermaid
sequenceDiagram
    autonumber
    actor User as User / Investor
    participant FE as "React Frontend (Analysis/Terminal)"
    participant BE as "FastAPI Endpoints (stocks.py / analysis.py)"
    participant Cache as "news_cache / news_decay (SQLite)"
    participant Collector as "NewsCollectorService + NewsImportanceAgent"
    participant Providers as "Alpha Vantage -> yfinance Fallback"
    participant Agent as NewsReportAgent
    participant LLM as OpenAIResponsesClient
    participant OpenAI as OpenAI API
    participant Recs as recommendations.py

    User->>FE: Select Symbol (e.g., TSLA) & Risk Profile
    FE->>BE: GET /api/v1/stocks/{symbol}/news?include_importance=true
    activate BE
    BE->>Cache: Check active SQLite articles & effective_weight
    alt Cache hit & not stale
        Cache-->>BE: Return active articles sorted by effective_weight
    else Cache miss / stale
        BE->>Providers: Fetch live news (Alpha Vantage -> yfinance)
        Providers-->>BE: Return normalized articles
        BE->>Collector: Deduplicate & classify only new articles
        Collector->>Cache: Persist articles, importance tier & watch symbol
        Cache-->>BE: Return scored active articles
    end
    BE-->>FE: Return articles with effective_weight & importance_tier
    deactivate BE

    FE->>FE: Display news cards & badges to User
    FE->>BE: POST /api/v1/analysis/news-report (articles + effective_weight + risk_profile)
    activate BE
    BE->>Agent: run(NewsReportRequest)
    activate Agent
    Agent->>Agent: Filter relevant articles & prioritize high-weight news
    Agent->>LLM: generate_json(instructions, prompt, schema)
    activate LLM
    LLM->>OpenAI: Request JSON completion (strict format)
    OpenAI-->>LLM: JSON response text
    LLM-->>Agent: Parsed JSON dict
    deactivate LLM
    Agent-->>BE: NewsReportAgentResult (Summary + Sentiment)
    deactivate Agent

    BE->>Recs: generate_recommendation(sentiment, article_weights, price_targets)
    activate Recs
    Recs-->>BE: Weighted + Target-Adjusted Recommendation (Buy/Hold/Sell)
    deactivate Recs

    BE-->>FE: NewsReportResult (Summary, Sentiment, Recommendation)
    deactivate BE
    FE->>BE: POST /api/v1/analysis/archive (persist report)
    FE->>User: Render AI stock report & StockChart markers
```

## Backend Setup

From the repository root:

```bash
python -m venv .venv
```

On macOS / Linux:

```bash
source .venv/bin/activate
pip install -r backend/requirements.txt
```

On Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

Create `backend/.env` from `backend/.env.example` and set:

```env
OPENAI_API_KEY=your_api_key_here
ALPHA_VANTAGE_API_KEY=your_alpha_vantage_key_here
OPENAI_MODEL=gpt-5.4-mini
OPENAI_REASONING_EFFORT=low
OPENAI_TIMEOUT_SECONDS=30
DATABASE_PATH=.cache/aisna.db
NEWS_SYNC_ENABLED=true
NEWS_SYNC_INTERVAL_SECONDS=3600
NEWS_SYNC_BATCH_SIZE=5
```

Run the backend:

```bash
cd backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8010
```

Run a one-off CLI news sync cycle (useful for scheduled/cron jobs):

```bash
cd backend
python -m app.jobs.sync_news --symbols AAPL MSFT NVDA --limit 5
```

API docs:

```text
http://127.0.0.1:8010/docs
```

## Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:5173`.

## Core Backend Endpoints

### Stock Data, Sync & News Cache

- `GET /api/v1/stocks/market/snapshot` — live market prices via `yfinance`
- `GET /api/v1/stocks/screener` — live analyst upside screener comparing current prices vs. consensus target prices, with sector, market-cap tier (`Mega`/`Large`/`Mid`/`Small`), sorting, and target freshness metadata
- `GET /api/v1/stocks/{symbol}` — live quote summary via `yfinance`
- `GET /api/v1/stocks/{symbol}/history` — OHLCV price history (`1mo`, `3mo`, `6mo`, `1y`)
- `GET /api/v1/stocks/{symbol}/news?include_importance=true` — active cached news sorted by time-decayed `effective_weight`, with Alpha Vantage → `yfinance` fallback and on-demand importance classification
- `POST /api/v1/stocks/sync` — manual/scheduled trigger for incremental collection, batch importance classification, and stale cache pruning

### AI Agent Endpoints

- `POST /api/v1/analysis/news-report` — generates a structured summary and sentiment analysis from one OpenAI call, fetches `yfinance` analyst target upside & rating recency in parallel, and applies importance-weighted + staleness-aware deterministic logic for the Buy / Hold / Sell recommendation (supports `Conservative`, `Balanced`, `Aggressive` risk profiles)
- `POST /api/v1/analysis/portfolio-report` — accepts portfolio holdings and returns diversification score, collective sentiment risk, summary, and advisory notes

### Persistence CRUD (SQLite)

- `GET / POST / POST .../bulk / DELETE /api/v1/portfolio/transactions` — SQLite-backed portfolio transaction persistence
- `GET / POST / POST .../bulk / DELETE /api/v1/analysis/archive` — SQLite-backed analysis report archive persistence

## Evaluation Workflow

The backend includes pytest-based evaluation tests covering synthetic regressions, risk profile focus, importance/decay lifecycle, and a 45-article annotated real-news benchmark (`real_news_benchmark.json`).

Run the deterministic CI suite from the `backend` directory:

```bash
pytest tests/evaluation -v
```

> **What the CI gate covers:** `pytest tests/evaluation` uses a deterministic `BenchmarkLLMClient` instead of OpenAI. It verifies the evaluation logic and the C3 threshold (fails below 80% accuracy), but it does **not** detect quality regressions of the real model or prompts. Use the live benchmark below for that.

Run a live OpenAI benchmark check against `real_news_benchmark.json` (`OPENAI_API_KEY` required):

```bash
python -m app.jobs.run_live_benchmark --output .cache/live_benchmark_report.json
```

The same check can be started from GitHub: **Actions → Live Benchmark → Run workflow** (requires the `OPENAI_API_KEY` repository secret). The job fails if accuracy drops below the threshold or p90 latency exceeds 5s, and uploads the JSON report as an artifact.

Evaluation files:

- `backend/app/evaluation/metrics.py`
- `backend/app/evaluation/schemas.py`
- `backend/app/jobs/run_live_benchmark.py`
- `backend/tests/evaluation/fixtures/agent_evaluation_cases.json`
- `backend/tests/evaluation/fixtures/risk_profile_evaluation_cases.json`
- `backend/tests/evaluation/fixtures/news_importance_decay_cases.json`
- `backend/tests/evaluation/fixtures/real_news_benchmark.json`
- `backend/tests/evaluation/test_agent_evaluation.py`
- `backend/tests/evaluation/test_risk_profile_evaluation.py`
- `backend/tests/evaluation/test_news_importance_decay_evaluation.py`
- `backend/tests/evaluation/test_real_news_benchmark_evaluation.py`

## Tests

The backend has two test suites located in [`backend/tests/`](backend/tests/):

- **API tests** ([`backend/tests/api/`](backend/tests/api/)) — verify FastAPI endpoints, SQLite repositories, news providers fallback, collector, decay/pruning, and agents using isolated stubs
- **Evaluation tests** ([`backend/tests/evaluation/`](backend/tests/evaluation/)) — verify AI agent quality thresholds, citation integrity, importance/decay behavior, and latency constraints

Run backend tests & lint from `backend`:

```bash
pytest tests/api -v
pytest tests/evaluation -v
ruff check .
```

Run frontend lint, Vitest tests, and build from `frontend`:

```bash
npm run lint
npm test -- --run
npm run build
```

## CI/CD Pipeline

The project uses GitHub Actions for continuous integration. The pipeline runs automatically on every push and pull request to `main` and consists of four parallel jobs:

- **Backend Tests** — runs `pytest tests/api`
- **Backend Evaluation Tests** — runs `pytest tests/evaluation`
- **Backend Lint** — runs `ruff check` to enforce code quality
- **Frontend Build** — runs `npm run lint`, `npm test -- --run`, and `npm run build`

Pipeline configuration: [`.github/workflows/ci.yml`](.github/workflows/ci.yml)

A separate, manually triggered **Live Benchmark** workflow ([`.github/workflows/live-benchmark.yml`](.github/workflows/live-benchmark.yml)) runs the real OpenAI evaluation on the 45-article benchmark. It is not part of the automatic pipeline, to avoid spending tokens on every push.

## AI Tools

A detailed report of all AI tools used during development (OpenAI API, Claude Code, Antigravity, Google Stitch) is available in [`tools.md`](tools.md).

## User Stories

| ID   | User Story                                                                                                                                                    | Priority | Status      |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | ----------- |
| US1  | As a user, I want to enter a stock ticker so that I can see information about a company.                                                                      | High     | Done        |
| US2  | As a user, I want to see the latest news about the selected company so that I can understand the current context.                                             | High     | Done        |
| US3  | As a user, I want to receive an AI-generated summary of the news so that I can save time.                                                                     | High     | Done        |
| US4  | As a user, I want to see whether the overall sentiment of the news is positive, negative, or neutral so that I can quickly understand the market perception.  | High     | Done        |
| US5  | As a user, I want to receive a simple Buy / Hold / Sell recommendation so that I can interpret the news more easily.                                          | Medium   | Done        |
| US6  | As a user, I want to see the reasoning behind the recommendation so that I can understand why that decision was suggested.                                    | Medium   | Done        |
| US7  | As a user, I want to save favorite tickers so that I can track them more easily.                                                                              | Medium   | Done        |
| US8  | As a user, I want to see my search history so that I can quickly return to previously analyzed companies.                                                     | Medium   | Done        |
| US9  | As a user, I want a clean and easy-to-use interface so that I can quickly access the information I need.                                                      | High     | Done        |
| US10 | As a developer, I want to automatically test the main functionalities so that I can reduce errors and ensure the application works correctly.                 | High     | Done        |
| US11 | As a developer, I want a CI/CD pipeline so that builds and tests run automatically on each commit.                                                            | Medium   | Done        |
| US12 | As a developer, I want to evaluate the AI agents' output so that I can verify that the results are coherent and useful.                                       | High     | Done        |
| US13 | As a user, I want to view an interactive historical stock price chart with sentiment overlays so that I can correlate news with price changes.                | Medium   | Done        |
| US14 | As a user, I want my selected risk profile to customize the AI news report focus so that the analysis aligns with my personal investment strategy.           | Medium   | Done        |
| US15 | As a user, I want to simulate holding a portfolio of stocks and receive an AI-generated portfolio risk assessment so that I can monitor collective sentiment.  | Low      | Done        |
