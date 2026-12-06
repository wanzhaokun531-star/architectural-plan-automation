import json
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import plan_cad_mutex as mutex
from plan_cad_mutex import PlanCadMutex


def read_lock(path):
    return json.loads(path.read_text("utf-8"))


def contend(path, barrier, release, result):
    barrier.wait(8)
    try:
        with PlanCadMutex(path, wait_seconds=0.4, poll_interval=0.05):
            result.send(("acquired", read_lock(path)["token"], os.getpid()))
            if not release.wait(8):
                raise AssertionError("parent did not finish its ownership checks")
    except RuntimeError as error:
        result.send(("busy", str(error), os.getpid()))


def die_holding_guard(path, result):
    # Model a worker exiting while it owns a job and is inside a brief update.
    with PlanCadMutex(path):
        with mutex._guard(path, time.monotonic() + 3, 0.05):
            result.send(read_lock(path))
            os._exit(23)


def hold_aged_job(path, proceed, result):
    # Only the informational start timestamp is aged. PID and creation time are real.
    with mock.patch.object(mutex.time, "time", return_value=time.time() - 7200):
        with PlanCadMutex(path):
            result.send(read_lock(path))
            if not proceed.wait(8):
                raise AssertionError("parent did not finish its long-job contention check")


def pause_before_publish(path, proceed, result):
    real_link = os.link

    def link(pending, destination):
        result.send(("before", read_lock(pending), destination.exists()))
        if not proceed.wait(8):
            raise AssertionError("parent did not resume publication")
        real_link(pending, destination)

    with mock.patch.object(mutex.os, "link", link):
        with PlanCadMutex(path):
            result.send(("after", read_lock(path)))


class PlanCadMutexTests(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(work) / "cad.lock"
        self.mp = mp.get_context("spawn")

    def worker(self, target, *args):
        receiver, sender = self.mp.Pipe(duplex=False)
        process = self.mp.Process(target=target, args=(self.path, *args, sender))
        process.start()
        sender.close()
        self.addCleanup(receiver.close)

        def finish():
            process.join(3)
            if process.is_alive():
                process.terminate()
                process.join(5)
            process.close()
        self.addCleanup(finish)
        return process, receiver

    def receive(self, pipe):
        self.assertTrue(pipe.poll(10), "worker did not publish evidence")
        return pipe.recv()

    def test_acquire_reenter_and_release(self):
        owner = PlanCadMutex(self.path, owner_tag="outer")
        with owner:
            record = read_lock(self.path)
            self.assertTrue(record["token"])
            if os.name == "nt":
                self.assertGreater(record["creationTime"], 0)
            with owner, PlanCadMutex(self.path, owner_tag="inner"):
                self.assertEqual(record, read_lock(self.path))
            self.assertTrue(self.path.is_file())
        owner.release()
        self.assertFalse(self.path.exists())

    def test_reclaims_dead_pid_lock(self):
        self.path.write_text(json.dumps({"pid": 99999999, "owner": "crashed"}), "utf-8")
        with PlanCadMutex(self.path, owner_tag="recovery"):
            self.assertEqual(read_lock(self.path)["owner"], "recovery")

    def test_live_legacy_pid_older_than_threshold_stays_locked(self):
        record = {"pid": os.getpid(), "owner": "old", "startedEpoch": time.time() - 9999}
        self.path.write_text(json.dumps(record), "utf-8")
        with self.assertRaises(RuntimeError):
            PlanCadMutex(self.path, stale_seconds=60).acquire()
        self.assertEqual(record, read_lock(self.path))

    def test_two_processes_cannot_overlap_an_aged_live_job(self):
        proceed = self.mp.Event()
        process, reader = self.worker(hold_aged_job, proceed)
        try:
            previous = self.receive(reader)
            self.assertGreater(time.time() - previous["startedEpoch"], 1800)
            with self.assertRaises(RuntimeError):
                PlanCadMutex(self.path).acquire()
            self.assertTrue(process.is_alive())
            self.assertEqual(previous, read_lock(self.path))
        finally:
            proceed.set()
        process.join(5)
        self.assertEqual(process.exitcode, 0)

    def test_blocks_when_live_foreign_pid_holds_lock(self):
        self.path.write_text(json.dumps({"pid": os.getppid(), "owner": "other"}), "utf-8")
        with self.assertRaises(RuntimeError):
            PlanCadMutex(self.path).acquire()

    def test_pid_reuse_is_verified_by_creation_time(self):
        if os.name != "nt" and not Path("/proc/self/stat").is_file():
            self.skipTest("no native process creation time")
        _, actual_creation = mutex._process_identity(os.getpid())
        self.path.write_text(json.dumps({"pid": os.getpid(), "creationTime": actual_creation - 1,
                                         "token": "previous-process"}), "utf-8")
        with PlanCadMutex(self.path):
            self.assertEqual(read_lock(self.path)["creationTime"], actual_creation)
            self.assertNotEqual(read_lock(self.path)["token"], "previous-process")

    @unittest.skipUnless(os.name == "nt", "Win32 access denied")
    def test_open_process_access_denied_preserves_foreign_owner(self):
        def denied(*args):
            mutex.ctypes.set_last_error(5)
            return None

        record = {"pid": os.getppid(), "creationTime": 1, "token": "denied"}
        self.path.write_text(json.dumps(record), "utf-8")
        with mock.patch.object(mutex, "_open_process", side_effect=denied):
            with self.assertRaises(RuntimeError):
                PlanCadMutex(self.path).acquire()
        self.assertEqual(read_lock(self.path), record)

    def test_invalid_records_do_not_authorize_deletion(self):
        self.assertFalse(mutex.is_pid_alive(-1))
        for raw in (b"", b"[", b"[]", b"null", b'{"pid":false}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaises(RuntimeError):
                    PlanCadMutex(self.path).acquire()
                self.assertEqual(self.path.read_bytes(), raw)

    def test_late_release_cannot_delete_new_generation_or_unreadable_record(self):
        old = PlanCadMutex(self.path)
        old.acquire()
        self.path.unlink()  # Simulate an external replacement on this private fixture.
        with PlanCadMutex(self.path):
            replacement = read_lock(self.path)
            with self.assertRaises(RuntimeError):
                old.acquire()
            old.release()
            self.assertEqual(read_lock(self.path), replacement)
        old.acquire()
        self.path.write_bytes(b"")
        old.release()
        self.assertEqual(self.path.read_bytes(), b"")

    def test_recovery_contenders_observe_one_winner_and_preserve_its_record(self):
        self.path.write_text(json.dumps({"pid": 99999999, "owner": "dead"}), "utf-8")
        barrier, release = self.mp.Barrier(3), self.mp.Event()
        workers = [self.worker(contend, barrier, release) for _ in range(2)]
        try:
            barrier.wait(8)
            answers = [self.receive(pipe) for _, pipe in workers]
            self.assertCountEqual([row[0] for row in answers], ["acquired", "busy"])
            _, token, pid = next(row for row in answers if row[0] == "acquired")
            self.assertEqual((read_lock(self.path)["token"], read_lock(self.path)["pid"]), (token, pid))
        finally:
            release.set()
        for process, _ in workers:
            process.join(5)
            self.assertEqual(process.exitcode, 0)
        self.assertFalse(self.path.exists())

    def test_full_payload_only_visible_after_publication(self):
        proceed = self.mp.Event()
        process, reader = self.worker(pause_before_publish, proceed)
        try:
            stage, pending, published = self.receive(reader)
            self.assertEqual(stage, "before")
            self.assertFalse(published)
            self.assertTrue(pending["token"])
            self.assertFalse(self.path.exists())
            with self.assertRaises(RuntimeError):
                PlanCadMutex(self.path).acquire()
        finally:
            proceed.set()
        stage, record = self.receive(reader)
        self.assertEqual((stage, record), ("after", pending))
        process.join(5)
        self.assertEqual(process.exitcode, 0)

    def test_crash_inside_guard_releases_os_lock_and_reclaims_dead_job(self):
        process, reader = self.worker(die_holding_guard)
        previous = self.receive(reader)
        process.join(5)
        self.assertEqual(process.exitcode, 23)
        with PlanCadMutex(self.path, wait_seconds=4, poll_interval=.05):
            current = read_lock(self.path)
            self.assertNotEqual(previous["token"], current["token"])
            self.assertEqual(current["pid"], os.getpid())

    def test_publish_failure_and_startup_exception_leave_no_held_job(self):
        owner = PlanCadMutex(self.path)
        with mock.patch.object(mutex.os, "link", side_effect=PermissionError("fixture")):
            with self.assertRaises(PermissionError):
                owner.acquire()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.with_suffix(".lock.pending").exists())
        with self.assertRaisesRegex(ValueError, "startup"):
            with owner:
                raise ValueError("startup")
        with PlanCadMutex(self.path):
            self.assertTrue(self.path.exists())


if __name__ == "__main__":
    unittest.main()
