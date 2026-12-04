"""job_watchers.prune: watchers who lost admin leave the room (PAR-053)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'ui'))

import job_watchers  # noqa: E402


class PruneTests(unittest.TestCase):
    def setUp(self):
        job_watchers._watchers.clear()
        self.left = []

    def leave(self, sid, room):
        self.left.append((sid, room))

    def test_only_non_admins_leave_and_lookups_are_cached(self):
        job_watchers.watch('job_1', 's1', 'boss')
        job_watchers.watch('job_1', 's2', 'boss')
        job_watchers.watch('job_1', 's3', 'still')
        calls = []

        def still_admin(name):
            calls.append(name)
            return name == 'still'

        job_watchers.prune('job_1', still_admin, self.leave)
        self.assertEqual(sorted(self.left), [('s1', 'job_1'), ('s2', 'job_1')])
        self.assertEqual(sorted(calls), ['boss', 'still'])
        self.assertEqual(job_watchers._watchers, {'job_1': {'s3': 'still'}})

    def test_a_failing_lookup_fails_closed(self):
        job_watchers.watch('job_1', 's1', 'boss')

        def broken(_name):
            raise RuntimeError('db down')

        job_watchers.prune('job_1', broken, self.leave)
        self.assertEqual(self.left, [('s1', 'job_1')])
        self.assertEqual(job_watchers._watchers, {})

    def test_forget_sid_clears_every_room(self):
        job_watchers.watch('job_1', 's1', 'boss')
        job_watchers.watch('job_2', 's1', 'boss')
        job_watchers.forget_sid('s1')
        self.assertEqual(job_watchers._watchers, {})


if __name__ == '__main__':
    unittest.main()
