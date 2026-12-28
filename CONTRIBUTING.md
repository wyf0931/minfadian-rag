# Contributing

Thanks for considering a contribution. This project is an Agentic RAG assistant over
the PRC Civil Code. It values **deterministic guarantees over prompt-only behavior** and
**measurable, reproducible results over demos**.

## Development setup

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

No API key is required for development: without `DEEPSEEK_API_KEY` the app runs in Mock
mode, where retrieval tools still execute for real. See
[docs/guides/HANDBOOK.md](docs/guides/HANDBOOK.md) for the full command and environment
variable reference.

## Ground rules

- **Grounding is deterministic.** Citation validation (G-01~G-04 in `app/grounding.py`)
  is a pure-function layer. Do not move correctness guarantees into prompt text.
- **No silent fallback.** Unsupported retrieval backends or missing live credentials must
  fail loudly (`exit 2` / explicit error), never degrade silently.
- **Metric SSOT.** All evaluation metrics live in `scripts/eval_metrics.py`. New scripts
  must reuse it rather than re-implement scoring formulas. Do not treat L2 recall
  diagnostics as a pass/fail gate (see `docs/evaluation/METRIC_DECISION.md`).
- **Mock must stay honest.** Mock output is always labeled as Mock; it must not pretend
  to be model output.
- **Secrets never enter the repository.** Only `.env.example` with empty placeholders is
  committed. `.env` and `.omatelier/` are gitignored.
- **No unverifiable claims.** If you could not run a check (e.g. live API or browser UI),
  say so explicitly in the PR description.

## Checks before opening a PR

```bash
ruff check app scripts tests
pytest
python scripts/smoke_cli.py --mock "夫妻共同债务怎么认定？"
python scripts/smoke_cli.py --mock "醉驾判几年"
```

Keep the offline unit suite fast (seconds, no network). If you add a slow or browser-based
check, keep it out of the default `pytest` run or document it as a separate script.

## Pull requests

- Keep changes focused; explain the root cause and the trade-offs.
- Update the relevant docs under `docs/` when behavior, thresholds, or contracts change.
- Preserve the frozen evaluation datasets under `data/eval/`; add new datasets rather
  than mutating existing ones.
- CI must pass (lint + offline tests + index rebuild + Mock smoke tests).
