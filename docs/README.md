# Documentation Index

Project documentation is grouped by purpose. Start with the root [README](../README.md)
for the overview and quick start.

## Architecture

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](architecture/ARCHITECTURE.md) | System overview, ADR-01~ADR-13, data flow, trade-offs, known limits |
| [GRAPH_AUDIT.md](architecture/GRAPH_AUDIT.md) | Read-only audit of retrieval/scoring coupling |
| [GRAPH_DECISION.md](architecture/GRAPH_DECISION.md) | Decision memo: whether to add graph expansion / change scoring |
| [GRAPH_PROBE.md](architecture/GRAPH_PROBE.md) | Offline cross-reference graph feasibility experiment |

## Evaluation

| Document | Contents |
|---|---|
| [METRIC_DECISION.md](evaluation/METRIC_DECISION.md) | **Metric SSOT (DEC-11)**: L0/L1/L2 layers and anti-gaming rules |
| [EVAL_METRIC_V2.md](evaluation/EVAL_METRIC_V2.md) | Executable scoring spec, power analysis, measured numbers |
| [GATE_CALIBRATION.md](evaluation/GATE_CALIBRATION.md) | Provenance and statistical critique of the retired `recall@5 ≥ 0.70` gate |
| [EVAL_REPORT.md](evaluation/EVAL_REPORT.md) | Golden-set evaluation reports (Round 1/2, Mock) |

## Guides

| Document | Contents |
|---|---|
| [HANDBOOK.md](guides/HANDBOOK.md) | Onboarding manual: layout, commands, environment variables, troubleshooting |
| [DEMO.md](guides/DEMO.md) | 3-minute demo script (historical snapshot; see banner) |

## Product

| Document | Contents |
|---|---|
| [USER_STORIES.md](product/USER_STORIES.md) | User stories, acceptance criteria, frozen contracts |
| [UX_AUDIT.md](product/UX_AUDIT.md) | UX audit and improvement decisions |
| [UI_SPEC_UX_FIX.md](product/UI_SPEC_UX_FIX.md) | UI/UX fix specification implemented in Chainlit 2.12 |

## Quality

| Document | Contents |
|---|---|
| [QA_REPORT.md](quality/QA_REPORT.md) | Independent acceptance report (Builder ≠ Verifier) |
| [QA_SMOKE_R4.md](quality/QA_SMOKE_R4.md) | Independent smoke verification for the runtime-settings/card/confidence work |
| [P0P1_CHANGESET.md](quality/P0P1_CHANGESET.md) | P0/P1 change memo |
| [P0P1_VERIFY.md](quality/P0P1_VERIFY.md) | Independent verification of the P0/P1 change set |
| [BUDGET_PAIRING_FIX.md](quality/BUDGET_PAIRING_FIX.md) | Fix for assistant/tool pairing when trimming the search budget |

## Project records

These are historical process records kept for traceability; they are not required to
run or understand the system.

| Document | Contents |
|---|---|
| [PROGRESS.md](project/PROGRESS.md) | Delivery ledger with evidence and replay commands |
| [PM_BRIEFING.md](project/PM_BRIEFING.md) | One-off progress/cost briefing |
| [FINOPS_REPORT.md](project/FINOPS_REPORT.md) | Cost and efficiency retrospective |
