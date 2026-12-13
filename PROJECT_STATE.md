# Project State — DeepSale-OSS

## Current Phase
- **Phase 0: Repository Foundation** — Completed (`main` initialized, public GitHub repo created, governance & plan committed).
- **Phase 1 approved** — The owner approved [v7](phase1_design.md) on 2026-12-13. [Product decisions](EXECUTION_PLAN.md#decisions) and [packages 1A–1F](PHASE1_TASKS.md#packages) govern this phase.
- **Current package 1A** — Preparing the isolated builder and baseline checks. No product code or live integrations in scope. 1B–1F are queued.
- **Acceptance** — DSH reports its changes and first run directly to the coordinator in Orca. A separate read-only reviewer checks the exact candidate, scope, evidence and order. Codex verifies independently and records a verdict before issuing further work. A worker report alone never releases a package.
- [x] Reviewed the main call paths and selected regression assertions. Recorded [initial decisions for 105 tracked Python files](PHASE1_TASKS.md#inventory) in the reference core. This number describes the source inventory only.

## Completed
- [x] Initialized clean local Git repository (`main`)
- [x] Added `README.md`, `LICENSE` (MIT), `.gitignore`, `AGENTS.md`, `EXECUTION_PLAN.md`, `PROJECT_STATE.md`
- [x] Created public GitHub repository and pushed initial commit

## Handoff
1. The private installation runs scheduled jobs. Keep all OSS environments isolated for development, testing and daily use. On the shared machine, exclude port 8520 and all existing DSH profiles, browser sessions, credentials, data, jobs, callbacks and delivery targets. Use simulated services for isolation checks.
2. After approval, Codex verifies the approved revision and isolates the builder before dispatch. In 1A, turn the reviewed behavior into synthetic cases and privacy checks. The current ignore rule matches `tests/test_no_secrets.py`. Check that a clean checkout includes that test.
3. Extract in order. 1B covers workspace ownership, generic signals, storage, deduplication and local identifiers. Require [coexistence evidence](EXECUTION_PLAN.md#coexistence) before integration. 1C consolidates screening, judgments, caching, retries and limits. 1D covers human decisions, export and simulated delivery. Record which implementation and executed test replace each retained behavior.
4. In 1E, DSH connects the real sidebar and read-only command to that engine. In 1F, Codex repeats the [host test](EXECUTION_PLAN.md#dsh-proof) from a clean copy with new input, verifies the [seven engineering checks](EXECUTION_PLAN.md#phase1-done) and tries to break all five invariants.
5. Record accepted packages, outstanding blockers and receipts here. Provide the migration comparison, an independently runnable candidate with isolation results, and a recorded host run with a verdict. The Product Owner reviews the phase outcome. Live sourcing begins in Phase 2. Full preset and distribution checks follow in Phase 3.
