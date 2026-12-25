"""Narrow checks for the actual pre-install handoff. No live configuration or CAD."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/tools"))
from plan_mcp_registration import NAME, inspect_binding, register, server_entry


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.config = self.folder / "client.json"
        self.python = Path(sys.executable)
        self.old, self.new = [self.folder / key for key in ("旧版", "新包")]
        for root in (self.old, self.new):
            (root/"tools").mkdir(parents=True)
            (root/"tools"/"cad_plan_mcp_server.py").touch()

    def test_split_launcher_and_root_cannot_report_ready(self):
        item = server_entry(self.old, self.python)
        item["env"]["PLAN_SKILL_ROOT"] = str(self.new)
        self.config.write_text(json.dumps({"mcpServers": {NAME: item}}), encoding="utf-8-sig")
        before = self.config.read_bytes()
        status = inspect_binding(self.config, self.new, self.python)
        self.assertTrue(status["present"])
        self.assertFalse(status["registered"])
        self.assertEqual(status["differences"], ["launcher"])
        self.assertEqual(inspect_binding(self.config, self.old, self.python)["differences"], ["PLAN_SKILL_ROOT"])
        self.assertEqual(before, self.config.read_bytes())

    def test_registration_preserves_unrelated_services_and_round_trips(self):
        other = {"command":"kept"}
        self.config.write_text(json.dumps({"mcpServers":{"other":other}}),encoding="utf-8")
        status = register(self.config, self.new, self.python)
        self.assertTrue(status["registered"])
        self.assertEqual(status,inspect_binding(self.config,self.new,self.python))
        servers = json.loads(self.config.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(servers["other"],other)
        self.assertEqual(servers[NAME],server_entry(self.new, self.python))

    def test_check_only_without_mcp_is_read_only(self):
        self.assertEqual(inspect_binding(self.config,self.new,self.python)["status"],"absent")
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()
