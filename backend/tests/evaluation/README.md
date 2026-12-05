# AI Agent Evaluation Workflow

This folder contains evaluation tests for the AISNA AI agents.

Fixtures include:

- `fixtures/agent_evaluation_cases.json`: synthetic summary, sentiment, and recommendation regression cases
- `fixtures/risk_profile_evaluation_cases.json`: risk-profile focus alignment cases (`Conservative`, `Balanced`, `Aggressive`)
- `fixtures/news_importance_decay_cases.json`: batch importance classification (`structural`, `tactical`, `ephemeral`), half-life decay ranking, pruning, and weighted recommendations
- `fixtures/real_news_benchmark.json`: 45 annotated real-news benchmark articles enforcing C3 sentiment accuracy (>= 80%), R2 citation integrity, and C1 latency (< 5s)

Run the deterministic CI suite from the `backend` directory:

```bash
pytest tests/evaluation -v
```

These CI tests do not call OpenAI (`BenchmarkLLMClient` / fixture outputs keep CI fast and token-free).
They validate the evaluation logic and thresholds, not the quality of the real model: a prompt or model regression is only caught by the live benchmark.
To evaluate `NewsReportAgent` and `NewsImportanceAgent` live against OpenAI on the 45-article benchmark (`OPENAI_API_KEY` required):

```bash
python -m app.jobs.run_live_benchmark --output .cache/live_benchmark_report.json
```

Or from GitHub: **Actions → Live Benchmark → Run workflow** (`.github/workflows/live-benchmark.yml`, uses the `OPENAI_API_KEY` repository secret).
