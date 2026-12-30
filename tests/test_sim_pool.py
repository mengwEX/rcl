"""A replay worker can be replaced without losing or reordering simulation jobs."""

import os
import sys
import unittest
from unittest.mock import patch

from integrations.rua import sim_pool


def tag(value):
    return value, os.getpid()


class PoolTests(unittest.TestCase):
    def test_environment_lifetime_reserves_handles_for_rendering(self):
        for limit in (512, 1024, 4096, 10240, 1048576):
            n = sim_pool.batches_per_worker(limit)
            self.assertTrue(1 <= n <= 32)
            self.assertLessEqual(128*n+256, limit)
        self.assertEqual(sim_pool.batches_per_worker(-1), 32)

    @unittest.skipUnless(sys.platform.startswith("linux"), "The simulator targets Linux")
    def test_recycling_preserves_multiple_ordered_passes(self):
        with patch.object(sim_pool, "batches_per_worker", return_value=2), sim_pool.physics_pool(1) as pool:
            results = list(pool.imap(tag, range(3)))
            results.extend(pool.imap(tag, range(3, 6)))
        self.assertEqual([x for x, _ in results], list(range(6)))
        self.assertEqual(len({pid for _, pid in results}), 3)
