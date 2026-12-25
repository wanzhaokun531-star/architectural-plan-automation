"""Tests for matching and reserving idle CAD profiles without registry writes."""
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
import owned_plan_host as host


@unittest.skipUnless(os.name == 'nt', 'Windows CAD runtime')
class WorkerReuse(unittest.TestCase):
    def setUp(self):
        self.base = 'CodexS1Native_test'
        self.name = self.base + '_PlanTrusted_0123456789ab'
        self.current = 'ordinary'
        self.config = dict(profile=self.base, previousDefaultProfile=self.current, profileRegistry='test',
                           acadPath=r'C:\CAD\acad.exe')
        self.trusted = r'C:\CAD\TArch'
        self.props = dict(PlanDrawSourceProfile=self.base, SECURELOAD=2, TRUSTEDPATHS=self.trusted,
                          ACAD='C:\\temp\\runs\\review-'+'a'*32+';C:\\other')
        mock = SimpleNamespace(HKEY_CURRENT_USER=1, OpenKey=lambda parent, key: nullcontext(key),
                               QueryValue=lambda *_: self.current, QueryInfoKey=lambda *_: (1,2,3),
                               QueryValueEx=lambda k,v: (self.props[v],1), EnumKey=lambda *_: self.name)
        self.enterContext(patch.dict(sys.modules, winreg=mock))
        self.check = self.enterContext(patch.object(host, '_confirmed_profile_exit', return_value=True))
        self.leases = self.enterContext(ExitStack())

    def pick(self):
        return host._idle_worker_profile(self.config, host.trusted_directories(self.trusted), self.leases)

    def test_fast_hint_still_requires_verified_exit(self):
        def pick():
            return host._idle_worker_profile(self.config,host.trusted_directories(self.trusted),self.leases,self.name)
        with patch.object(sys.modules['winreg'],'EnumKey',side_effect=AssertionError('full scan')):
            self.assertEqual(pick(),self.name)
        self.leases.close()
        self.check.return_value=False
        self.assertIsNone(pick())

    def test_resource_shortage_is_not_a_cache_miss(self):
        error=OSError()
        error.winerror=1450
        self.check.side_effect=error
        with self.assertRaises(OSError):self.pick()

    def test_exclusive_until_closed(self):
        self.assertEqual(self.pick(), self.name)
        self.assertIsNone(self.pick())
        self.leases.close()
        self.assertEqual(self.pick(), self.name)

    def test_foreign_owner_or_different_trust(self):
        for field, value in [('PlanDrawSourceProfile','other'), ('SECURELOAD',0),
                             ('TRUSTEDPATHS', self.trusted + ';C:\\other'), ('ACAD',r'C:\unrelated')]:
            with self.subTest(field=field), patch.dict(self.props, {field:value}):
                self.assertIsNone(self.pick())
        self.check.assert_not_called()

    def test_current_profile_never_selected(self):
        self.current = self.name
        self.assertIsNone(self.pick())
        self.check.assert_not_called()

    def test_live_worker_and_missing_receipt_skipped(self):
        self.check.return_value = False
        self.assertIsNone(self.pick())
        self.check.side_effect = FileNotFoundError('missing exit')
        self.assertIsNone(self.pick())
        self.check.side_effect = None
        self.check.return_value = True
        self.assertEqual(self.pick(), self.name)


class ProfileWrites(unittest.TestCase):
    @patch.object(host.time, 'sleep')
    def test_same_key_and_shared_budget(self, sleep):
        from unittest.mock import Mock, call
        error = OSError()
        error.winerror = 1450
        raw = Mock(side_effect=[error, None, error, error, error])
        write = host._profile_writer(raw)
        write("leased", "one")
        with self.assertRaises(OSError):
            write("leased", "two")
        self.assertEqual(raw.call_args_list, [call("leased", "one")]*2 + [call("leased", "two")]*3)
        self.assertEqual(sleep.call_args_list, [call(1), call(3), call(6)])

    @patch.object(host.time, 'sleep')
    def test_access_denied_not_retried(self, sleep):
        from unittest.mock import Mock
        write = host._profile_writer(Mock(side_effect=PermissionError()))
        with self.assertRaises(PermissionError):
            write("leased", "one")
        sleep.assert_not_called()
