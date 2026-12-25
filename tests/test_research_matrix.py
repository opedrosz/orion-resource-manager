import unittest
from research_matrix import experiment


class AdmissionResearchTests(unittest.TestCase):
    def test_boundary_and_pressure(self):
        rows = experiment()
        self.assertEqual([r["state"] for r in rows],
                         ["completed", "blocked_memory", "blocked_memory", "completed"])
        self.assertEqual([r["calls"] for r in rows], [1, 0, 0, 1])
        self.assertTrue(all(r["slot_free"] for r in rows))

    def test_reproducible_without_host_telemetry(self):
        self.assertEqual(experiment(), experiment())
