# FinOps: isolated AXS worker cadence

The existing transactional outbox is not replaced. Commit, event_uid, payload
hashes, tenant isolation, SKIP LOCKED, delivered_at and retry timestamps keep
their existing semantics. The scheduler defaults to the old cadence. Enable
only in an isolated environment with `AXS_FINOPS_ADAPTIVE_WORKERS=1`.

* Audit: 15 s during startup, attempted work, and retry windows (330 s);
  after idle, wake on an outer transaction's commit or reconcile at 900 s.
* Local webpush: 5 s while active, 420 s watchdog in idle; the external
  residential live-history mode deliberately keeps its existing cadence.
* Retention worker is unchanged. Local signal is not a durable queue; the
  actual outboxes are. An external writer or a process restart not covered
  by a local signal is handled by startup or the watchdog. Nonproduction
  EVENT replication from such writes may be delayed up to the watchdog.
* No database migrations, schema changes, credential changes, or prod rollout.
  A failed cycle stays hot. A disabled flag restores legacy cadence on restart.

Validation: stdlib unittest plus a real SQLAlchemy SQLite session; cold quiet,
watchdog, outer commit, rollback, nested transaction, in-flight scan race,
retry window, exception, disabled feature, cancellation. These tests validate
the scheduler, not production PostgreSQL throughput or actual Neon billing.
Monitor Railway worker logs and Neon compute state/cost after the isolated
release. Keep original deployment commit for rollback.
