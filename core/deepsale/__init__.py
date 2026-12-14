"""DeepSale-OSS engine package.

The package keeps one responsibility per module: workspace ownership
(:mod:`deepsale.workspace`), the instance lock and lifecycle
(:mod:`deepsale.runtime`), the loopback transport (:mod:`deepsale.service`),
human review (:mod:`deepsale.review`), authorized delivery
(:mod:`deepsale.delivery`), table outboxes (:mod:`deepsale.sinks`), feedback
(:mod:`deepsale.feedback`), safe exports (:mod:`deepsale.export`) and the local
console (:mod:`deepsale.cli`). All of them read the same per-client SQLite ledger.
"""
