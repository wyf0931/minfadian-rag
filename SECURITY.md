# Security Policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private
vulnerability reporting ("Security" → "Report a vulnerability") or contact the maintainer
directly. Include reproduction steps and the affected commit. We aim to acknowledge
reports within 7 days.

## Scope and security model

- **Secrets**: no API keys are stored in the repository. `.env` and runtime settings
  under `.omatelier/` are gitignored. Do not commit real credentials, tokens, or private
  paths; CI and `scripts/qa_adversarial.py` scan for common secret patterns.
- **Runtime config**: `.omatelier/ui_settings.json` may hold a local API key with `0600`
  permissions. Never log or display key material; use `app.settings.mask_key` /
  `mask_config`.
- **Untrusted input**: user questions are untrusted text. The app does not execute user
  content, does not upload files (Chainlit uploads are disabled), and validates citations
  against the local corpus before rendering.
- **Out of scope**: this project is a technical demo, not legal advice. Prompt-injection
  resistance is tested against the retrieval/grounding boundary, but no absolute
  guarantee is claimed for upstream model behavior.

## Data licensing

The corpus is the promulgated text of the PRC Civil Code (2020-05-28) sourced from the
Supreme People's Court website. See `README.md` and `data/court-233181/README.md` for
provenance and the currency caveat (`currency_verified=false`).
