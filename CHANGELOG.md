# Changelog

## [0.1.0] — unreleased

Extracted from `HLLMR/curia-app` `tools/foreman`, where it was built as internal
tooling for an AI-assistant platform that is being archived.

- Engine ported: board, pipeline, runner, ledger, distill, CLI (1,719 LOC)
- Package `foreman` -> `curia`; env prefix `FOREMAN_` -> `CURIA_`; state dir
  `.foreman` -> `.curia`
- Roles resolve to `roles/` instead of the platform's `.claude/agents/`
- Four code-track roles carried over; the marketing track was not
- 86 tests passing
