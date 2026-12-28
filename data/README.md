# Data

| Path | Tracked | Purpose |
|---|---|---|
| `court-233181/` | yes | Corpus source and structured artifacts: `raw/` (HTML dump), `processed/` (Markdown), `structured/` (`articles.jsonl`, `chunks_*.jsonl`, `refs.jsonl`, `catalog.json`, `meta.json`), `scripts/` (build/verify). See its `README.md`. |
| `index/minfadian.db` | yes | Prebuilt SQLite FTS5 index (~1.7 MB) so a fresh clone runs without rebuilding. Rebuild idempotently with `python scripts/build_index.py`. |
| `eval/*.jsonl` | yes | Frozen evaluation sets (`dev_queries_v2.jsonl` default 36 queries, `dev_queries.jsonl` v1, `golden_queries.smoke.jsonl`, `golden_queries.holdout.jsonl`, `qa_in_domain_round2.jsonl`). |
| `eval/*_report*.json` | yes | Archived evaluation evidence written by `scripts/eval.py` and QA scripts. |

Notes:

- Corpus version is the promulgated text of 2020-05-28; `currency_verified=false`
  (effectiveness has not been verified against the current consolidated version).
- Do not mutate frozen evaluation sets; add new files instead.
- `jieba` must be the same version on index and query sides; rebuild the index after
  upgrading it.
