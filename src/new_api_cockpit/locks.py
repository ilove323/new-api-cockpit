"""Monitoring-database advisory locks shared across application processes.

Session and transaction locks share the same PostgreSQL identifier space.
Keep existing balance/notification IDs stable; scheduler leadership must have
its own ID. Do not change these IDs during a rolling worker replacement.
"""

BALANCE_LOCK = 90216321
# Reserved for old workers; current delivery uses per-channel receipts.
NOTIFICATION_LOCK = 90216322
QUOTA_SCHEDULER_LOCK = 90216323

# Two-key advisory-lock namespace; it cannot collide with the bigint locks above.
REPORT_SNAPSHOT_NAMESPACE = 90216324

# A session leader lock, never the short-lived balance transaction lock.
BALANCE_SCHEDULER_LOCK = 90216325

# Per-user, request-scoped model testing. No task or result persistence.
INTELLIGENCE_NAMESPACE = 90216326

# Image requests use session locks on dedicated connections, never a pool.
IMAGE_STUDIO_USER_NAMESPACE = 90216327
IMAGE_STUDIO_SLOT_NAMESPACE = 90216328

# Global slots for the long-lived drawing requests, separate from user locks.
INTELLIGENCE_SLOT_NAMESPACE = 90216330

# A dedicated connection holds this session lock across pending/source/active
# commits. The second int32 key hashes the stable source instance and user ID.
USER_PAT_NAMESPACE = 90216329
