# AGENTS.md — DeepSale-OSS Multi-Agent Engineering Rules

This repository is a **public open-source repository** (`deepsale-oss`). Every AI agent (Antigravity, DeepSeek Harness / DSH, Codex, Claude Code, etc.) working here MUST obey these rules strictly.

## 1. Public Open-Source Safety Red Lines (Zero Tolerance)

1. **NO personal paths**: Never commit machine-specific absolute paths (e.g., Windows drive paths, personal usernames, or private workspace paths). All paths must be resolved dynamically via environment variables, `Path.home()`, `sys.executable`, or `shutil.which()`.
2. **NO secrets or live identifiers**: Never commit API keys, tokens, cookies, WeCom/Feishu/Slack webhooks, Corp IDs, Chat IDs, Agent IDs, Tencent Docs/SmartSheet file or sheet IDs, or private customer data.
3. **NO real private databases or scraped PII**: Never commit `.db`, `.sqlite`, run logs, exports, or real user/lead records. Tests must use anonymized synthetic fixtures only.
4. **Never modify external reference repos**: When porting battle-tested modules from any private reference checkout, treat the source strictly as **read-only**.

## 2. Architecture & Product Non-Negotiables

Read [EXECUTION_PLAN.md](EXECUTION_PLAN.md) and [PROJECT_STATE.md](PROJECT_STATE.md) before starting work.

1. **Dual Entry Points**: Keep the DSH Sidebar UI (`@deepsale/dsh-plugin`) and the DSH Preset conversational mode backed by a single shared API client (`ops.js`) and local engine (`serve_8520.py`).
2. **Human-in-the-Loop Delivery**: Agents must never push external IM cards directly without explicit human confirmation.
3. **Dual Operating Modes**:
   - `self-hosted` (default single workspace under `~/.deepsale/workspaces/default/`): hide multi-client complexity in UI.
   - `agency` (FDE multi-client managed mode under `~/.deepsale/workspaces/clients/<client_id>/`): strict physical isolation of SQLite DB, `secrets.env`, packs, and sinks per `workspace_id`.
4. **Multi-Platform Native**: All core models, storage, verifier, deduplication, and sinks operate on platform-agnostic `LeadSignal` objects—never hardcode single-platform fields into core tables.
5. **Dynamic Industry Packs**: Industry packs (`pack.yaml` + optional `rules.py` + `golden_cases.json`) must be discovered dynamically from the engine API, never hardcoded as static enums in the UI/plugin layer.

## 3. Collaboration Workflow

- **Coordinator / Architect (Antigravity)**: Owns architecture contracts, task scoping, privacy review, diff review, and public docs.
- **Primary Builder & DSH Verifier (DSH)**: Owns module extraction/sanitization, feature implementation, tests, and real-host DSH plugin/preset verification.
- **Pre-Release Security Auditor (Codex)**: Invoked selectively before public milestones for strict security, privacy, and cross-platform install audits.
- Update [PROJECT_STATE.md](PROJECT_STATE.md) at the end of every completed milestone.
