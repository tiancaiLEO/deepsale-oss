# AGENTS.md — DeepSale-OSS Governance, Boundaries & Anti-Drift Locks

This is a **public open-source repository** (`deepsale-oss`). Every AI agent working here MUST obey these rules strictly.

## 1. Local Private Reference Lookup (Zero-Leak Pattern)

- If a gitignored `.local-context.md` exists at the repository root (or `DEEPSALE_REFERENCE_REPO` env var is set), read it for the local **read-only** reference baseline path.
- **STRICT**: Never commit `.local-context.md`, never copy any path/ID/secret from it into tracked files, and never modify the reference repository.

## 2. Single Point of Accountability

- **Sole Technical Lead & Verifier — Codex**: Owns architecture, simplification, contracts, task specs for DSH, code diff review, red-team verification, and merge readiness.
- **Primary Builder & DSH Verifier — DeepSeek Harness (DSH)**: Executes scoped implementation, sanitization, test writing, and real-host DSH plugin/preset verification under Codex's specs.
- **External Reviewer / Emergency Fallback — Antigravity**: Dormant during normal engineering; invoked only for release-gate UX/docs polish or when Codex/DSH stall twice on the same blocker.
- **Product Owner (Human)**: Approves 1-page phase designs and verifies black-box DONE deliverables—never required to read line-by-line code diffs or manually manage worktrees.

## 3. Explicit Non-Goals (Scope Freeze — Violators Rejected Immediately)

Do **NOT** build or introduce any of the following:
1. **No multi-user Web SaaS / Auth / Billing**: DeepSale-OSS runs locally inside DSH (Self-Hosted or FDE Agency local console), NOT as a hosted SaaS website.
2. **No heavy infrastructure dependencies**: Do NOT introduce PostgreSQL, MySQL, Redis, RabbitMQ, Celery, Kafka, or mandatory Docker. Local **SQLite + lightweight Python service** is the required runtime.
3. **No frontend framework rewrite**: Do NOT rebuild the DSH sidebar UI in Next.js/React/Vue from scratch; sanitize, simplify, and dynamically extend the proven lightweight client UI.
4. **No automated outreach or anti-bot bypass**: Never implement auto-like, auto-comment, auto-DM, auto-follow, or CAPTCHA/anti-bot bypasses. Discovery is strictly read-only.
5. **No premature platform sprawl**: Do NOT add overseas platforms (X/Reddit/LinkedIn) or extra domestic platforms before Xiaohongshu (Phase 2–3) and Boss Zhipin (Phase 4) pass DONE.
6. **No speculative over-abstraction**: Do NOT create empty multi-layer factory/plugin hierarchies with only one implementation. Every abstraction must pay for itself immediately.

## 4. Five Non-Negotiable Invariants (Must Be Enforced by Automated Tests)

1. **Zero Privacy Leaks**: Zero personal drive paths, usernames, API keys, tokens, cookies, WeCom/Feishu/Slack IDs or webhooks, Tencent Docs/SmartSheet IDs, private DBs, or scraped PII in tracked files.
2. **Read-Only Reference Discipline**: Reference baseline is strictly read-only; defective or bloated legacy code must be simplified or replaced rather than blindly copied.
3. **Human-in-the-Loop Delivery**: No code path may push an execution card to external IM without explicit human approval.
4. **Strict Multi-Client Physical Isolation**: In `agency` mode, `client_A` DB, credentials, packs, schedules, callbacks, and sinks can never bleed into `client_B`.
5. **Read-Only Discovery & Paid-Source Gate**: Discovery never performs write actions; paid drivers (e.g., TikHub) fail closed unless explicitly opted in with budget guardrails.

## 5. Four Anti-Drift Locks (Preventing Wasted Tokens & Sloppy Delivery)

1. **Lock 1 — 1-Page Design Gate Before Coding**: Before starting each Phase's implementation, Codex MUST present a concise (≤ 1 page) plain-language Design & Simplification Plan (what to keep, what to cut, new interfaces, how DONE will be proved). **No production code until the Product Owner replies "Approved".**
2. **Lock 2 — Evidence Receipt Required (No Verbal "Done")**: Every Phase completion claim MUST include a **Verification Receipt** containing:
   - Exact test command + real exit code `0` + test counts (including invariant, property/regression, and privacy-scan tests);
   - Module count & `git diff --stat` (proving codebase stays lean);
   - Real execution artifacts/output paths proving black-box DONE items;
   - Item-by-item DONE checklist mapped to evidence.
3. **Lock 3 — Red-Team Counterexample Check**: Before signing off DSH's work, Codex must actively try to break all 5 invariants (cross-client bleed test, unapproved push test, leak injection test, ungated paid-driver call test).
4. **Lock 4 — Two-Strike Escalation**: If any blocker fails twice in a row, STOP burning tokens immediately, record the exact root cause in `PROJECT_STATE.md`, and escalate to the Product Owner (or fallback reviewer).
