"""Advisory lock identifiers must not collide across monitoring subsystems."""

import unittest

from new_api_cockpit import locks, quota_schedule


class AdvisoryLockTest(unittest.TestCase):
    def test_identifiers_are_distinct_and_existing_transactions_keep_their_ids(self):
        self.assertEqual(locks.BALANCE_LOCK, 90216321)
        self.assertEqual(locks.NOTIFICATION_LOCK, 90216322)
        self.assertEqual(quota_schedule.LEADER_LOCK, locks.QUOTA_SCHEDULER_LOCK)
        self.assertEqual(
            len(
                {
                    locks.BALANCE_LOCK,
                    locks.NOTIFICATION_LOCK,
                    locks.QUOTA_SCHEDULER_LOCK,
                    locks.BALANCE_SCHEDULER_LOCK,
                }
            ),
            4,
        )
