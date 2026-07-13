# Production-Grade tapfile Implementation Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** Turn the minimal tapfile prototype into a production-ready local file protocol application for heterogeneous LLM agent collaboration.

**Architecture:** Keep the file system as the canonical message store, but add production properties: schema versioning, atomic writes, advisory file locks, stable JSON error codes, receipts as parsed state rather than substring scans, diagnostics, bounded watch loop, and git worktree helpers. Avoid daemon-first complexity; real-time bridges can layer on top later.

**Tech Stack:** Python 3.11 standard library, pytest, argparse CLI, GitHub Actions.

---

### Task 1: Core durability primitives

**Objective:** Add atomic writes, exclusive locks, schema version, parsed receipt state, status and doctor APIs.

**Files:**
- Modify: `src/tapfile/protocol.py`
- Test: `tests/test_tapfile.py`

**TDD:** Add failing tests for `.tmp` cleanup, schema metadata, duplicate ack idempotence, parsed receipt filtering, and doctor status.

### Task 2: Production CLI commands

**Objective:** Add `status`, `doctor`, `watch`, `worktree init`, and structured error output.

**Files:**
- Modify: `src/tapfile/cli.py`
- Test: `tests/test_cli.py`

**TDD:** Add failing CLI tests for new commands and error return codes.

### Task 3: Packaging and docs

**Objective:** Update README for production usage, add architecture docs, ensure packaging excludes generated files.

**Files:**
- Modify: `README.md`, `pyproject.toml`, `.gitignore`
- Create: `docs/architecture.md`

### Task 4: Verification and release hygiene

**Objective:** Run full tests, editable install smoke test, CI check, clean git status, commit and push.

**Commands:**
- `python3 -m pytest -q`
- `python3 -m pip install -e .`
- CLI smoke test in temp directory
- `git status --short`
- commit and push
