# healing-agent

An agent that watches failing CI runs, reproduces the failure in a Docker sandbox,
writes a fix, verifies it, and opens a pull request for human review.

Layout:

- `agent/`       orchestrator and tools (Phase 3)
- `sandbox/`     Docker repro environment (Phase 2)
- `ghclient/`    webhook and GitHub API client (Phases 1 and 5)
- `evaluation/`  benchmark runner (Phase 6)
- `bugs/`        bug patches and manifest.json (answer key)
- `docs/spec.md` v1 spec

See `docs/spec.md` for scope and rules.
