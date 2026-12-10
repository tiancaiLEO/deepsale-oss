# Project State — DeepSale-OSS

## Current Phase
- **Phase 0: Repository Foundation** — Completed (`main` initialized, public GitHub repo created, governance & plan committed).
- **Next Milestone**: **Phase 1: Core Engine Sanitized Extraction & Dual-Mode Workspace Isolation**.

## Completed
- [x] Initialized clean local Git repository (`main`)
- [x] Added `README.md`, `LICENSE` (MIT), `.gitignore`, `AGENTS.md`, `EXECUTION_PLAN.md`, `PROJECT_STATE.md`
- [x] Created public GitHub repository and pushed initial commit

## Next Actions (Phase 1)
1. Define core interfaces: `LeadSignal`, `WorkspaceContext`, `PlatformAdapter`, `FetchDriver`, `SinkAdapter`.
2. Add automated privacy/secret/hardcoded-path guard test (`tests/test_no_secrets.py`).
3. Extract and sanitize verified core modules (read-only from private baseline) into `core/deepsale/`.
4. Implement single-user (`default`) and FDE multi-client (`clients/<id>`) physical isolation + local HTML/CSV exporter.
