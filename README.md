# DeepSale-OSS

An open-source, multi-platform, multi-industry AI buyer-intent SDR system built for **DeepSeek Harness (DSH)**.

DeepSale-OSS helps solo operators, teams, and Forward Deployed Engineers (FDE) discover verified buyer-intent leads across platforms, review them with evidence gates, and deliver actionable lead cards—without modifying accounts or sending unsolicited messages.

## Core Design Principles

1. **Evidence-First & Read-Only Discovery**: Never auto-like, auto-comment, or auto-DM. Every lead card requires verifiable public source evidence.
2. **Human-in-the-Loop Delivery**: Agents prepare, score, and queue leads, but never push external IM execution cards without explicit human approval.
3. **Dual Entry Points (Built for DSH)**:
   - **Sidebar UI Panel (`@deepsale/dsh-plugin`)**: Visual task management, schedules, review queue, funnel dashboard, and settings.
   - **Conversational Preset Mode (`DeepSale Preset`)**: Natural-language workflow for onboarding, new industry-pack incubation SOP, ad-hoc runs, and diagnostics.
4. **Dual Operating Modes**:
   - **Self-Hosted (Single Workspace)**: Zero-friction single-user local setup (`~/.deepsale/workspaces/default/`).
   - **Managed / FDE (Multi-Client Isolation)**: Physically isolated per-client databases, credentials, packs, and IM/spreadsheet sinks (`~/.deepsale/workspaces/clients/<client_id>/`).
5. **Multi-Platform & Multi-Industry Ready**:
   - Unified platform-agnostic `LeadSignal` model (`PlatformAdapter × FetchDriver`).
   - Phase 2 ships Xiaohongshu (`bsk` read-only browser default + optional paid `tikhub` driver for high-volume / low-risk FDE delivery); Phase 4 adds Boss Zhipin without schema rewrites.

## Status

Currently in **Phase 0 (Repository Initialization & Architecture Foundation)**.  
See [EXECUTION_PLAN.md](EXECUTION_PLAN.md) and [PROJECT_STATE.md](PROJECT_STATE.md) for the roadmap and current progress.

## License

[MIT](LICENSE)
