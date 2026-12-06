import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from plan_cad_mutex import PlanCadMutex


class PlanCadMutexTests(unittest.TestCase):
    def test_acquire_reenter_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "cad.lock"
            with PlanCadMutex(lp, owner_tag="outer"):
                self.assertTrue(lp.is_file())
                with PlanCadMutex(lp, owner_tag="inner"):
                    self.assertTrue(lp.is_file())
                # Still held by outer
                self.assertTrue(lp.is_file())
            self.assertFalse(lp.exists())

    def test_reclaims_dead_pid_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "cad.lock"
            lp.write_text(
                json.dumps({"pid": 99999999, "owner": "crashed", "startedEpoch": time.time()}),
                encoding="utf-8",
            )
            with PlanCadMutex(lp, owner_tag="recovery"):
                data = json.loads(lp.read_text(encoding="utf-8"))
                self.assertEqual(data["pid"], os.getpid())
                self.assertEqual(data["owner"], "recovery")
            self.assertFalse(lp.exists())

    def test_reclaims_stale_timeout_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "cad.lock"
            # Current PID is alive, but startedEpoch is way older than stale_seconds
            lp.write_text(
                json.dumps({"pid": os.getpid(), "owner": "old", "startedEpoch": time.time() - 9999}),
                encoding="utf-8",
            )
            with PlanCadMutex(lp, owner_tag="fresh", stale_seconds=60.0):
                data = json.loads(lp.read_text(encoding="utf-8"))
                self.assertEqual(data["owner"], "fresh")
            self.assertFalse(lp.exists())

    def test_blocks_when_live_foreign_pid_holds_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "cad.lock"
            # Use parent PID (guaranteed alive and != os.getpid())
            parent_pid = os.getppid()
            lp.write_text(
                json.dumps({"pid": parent_pid, "owner": "other", "startedEpoch": time.time()}),
                encoding="utf-8",
            )
            with self.assertRaises(RuntimeError):
                PlanCadMutex(lp, owner_tag="blocked", wait_seconds=0.0).acquire()


if __name__ == "__main__":
    unittest.main()
