import unittest
from research_matrix import experiment


class AdmissionResearchTests(unittest.TestCase):
    def test_boundary_and_pressure(self):
        rows = experiment()
        self.assertEqual([r["state"] for r in rows],
                         ["completed", "blocked_memory", "blocked_memory", "completed",
                          "completed"])
        self.assertEqual([r["calls"] for r in rows], [1, 0, 0, 1, 1])
        self.assertTrue(all(r["slot_free"] for r in rows))
        self.assertEqual(rows[-1]["initial_state"], "blocked_memory")
        self.assertEqual(rows[-1]["history"],
                         ["queued", "started", "blocked_memory", "started", "completed"])

    def test_reproducible_without_host_telemetry(self):
        self.assertEqual(experiment(), experiment())
