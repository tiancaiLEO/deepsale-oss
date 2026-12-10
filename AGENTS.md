# AGENTS.md — DeepSale-OSS Governance & Collaboration Rules

This is a **public open-source repository** (`deepsale-oss`). All agents working here MUST obey these non-negotiable rules.

## 1. Single Point of Accountability (Role Ownership)

- **Sole Technical Lead & Verifier — Codex**: Owns architecture, simplification, decomposition, task delegation, code review, automated verification, and merge readiness. Codex decides *how* to structure code, *what* to reuse vs rewrite, and *whether* to spawn Orca worktrees.
- **Primary Builder & DSH Verifier — DeepSeek Harness (DSH)**: Executes scoped implementation, sanitization, refactoring, test writing, and real-host DSH plugin/preset verification under Codex's specs.
- **Optional External Reviewer / Fallback — Antigravity**: Dormant during routine engineering. Invoked only for major UX/docs polish before public release or emergency fallback.
- **Product Owner (Human)**: Sets product goals, approves boundaries/DONE criteria, and verifies tangible black-box outcomes (running UI, CLI, and deliverables)—never required to micromanage internal code diffs or manually juggle worktrees.

## 2. Non-Negotiable Invariants (Must Be Enforced by Automated Tests)

1. **Zero Privacy Leaks**: Never commit personal paths, usernames, API keys, tokens, cookies, WeCom/Feishu/Slack IDs or webhooks, Tencent Docs/SmartSheet IDs, private DBs, logs, or real scraped PII.
2. **Read-Only Reference Discipline**: Any private reference repository is strictly read-only. Never modify it and never leak its paths or identifiers into this repository.
3. **Human-in-the-Loop External Delivery**: Agents must never push execution cards to external IM channels without explicit human approval.
4. **Strict Multi-Client Isolation**: In `agency` (managed multi-client) mode, one client's DB, credentials, packs, schedules, and sinks can never bleed into another client's workspace.
5. **Read-Only Discovery & Paid-Source Gate**: Discovery flows never perform write actions (like/comment/DM); paid data drivers (e.g., TikHub) require explicit opt-in gates.

## 3. Engineering Ethos

- Prefer **radical simplicity**: cut redundant legacy dual-paths and dead code when porting from any reference baseline; keep the codebase lean and testable.
- Turn every known bug and invariant into an automated regression or property test.
- Keep [PROJECT_STATE.md](PROJECT_STATE.md) up to date on every milestone commit so any agent can seamlessly resume with zero context loss.
