"""Check the normal CAD quit receipt and the two observed failure boundaries."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/architectural-plan-automation/native"))
from owned_plan_host import verify_owned_quit


class OwnedQuitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.owner = dict(session=str(self.path), processId=4321, nonce="test")
        self.final = dict(self.owner, workerExited=True, workerExitCode=0, stillRunningOwnedWorker=False,
                          forcedTermination=False, userCadTouched=False, readyIdentityConfirmed=True,
                          nativeQuitConfirmed=True)
        self.write("isolation-host-receipt.json", self.owner)
        self.write("quiet-ready.json", dict(self.owner, phase="session-ready"))
        self.write("native.quit.done", dict(self.owner, phase="QuitWillStart", id="request"))
        self.write("queue/step.active.json", dict(id="request", op="quit", dir=str(self.path / "quit")))
        self.write("quit/step.done.json", dict(phase="queued", processId=4321, id="request",
                                             ok=True, idleSamples=25, stableMS=3040, dbmod=0))
        self.write("quit/native-begin.json", dict(phase="BeginQuit", processId=4321, id="request"))

    def write(self, name, payload):
        file = self.path / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps(payload), encoding="utf-8")

    def test_ack_matches_native_event_and_clean_exit(self):
        verify_owned_quit(self.path, self.final)

    def test_controller_must_observe_the_native_marker(self):
        with self.assertRaises(ValueError):
            verify_owned_quit(self.path, dict(self.final, nativeQuitConfirmed=False))

    def test_queued_request_cannot_mask_exit_70(self):
        with self.assertRaises(ValueError):
            verify_owned_quit(self.path, dict(self.final, workerExitCode=70, forcedTermination=True))

    def test_another_sessions_event_is_not_proof(self):
        self.write("quit/native-begin.json", dict(phase="BeginQuit", processId=4567, id="request"))
        with self.assertRaises(ValueError):
            verify_owned_quit(self.path, self.final)


if __name__ == "__main__":
    unittest.main()
