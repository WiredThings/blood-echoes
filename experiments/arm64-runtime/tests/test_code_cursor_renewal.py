"""A clean closing query may only renew the exact code receipt it checked."""
import json
import unittest
from unittest.mock import patch

import startup_change_journal as journal
import test_code_registration as closure
import test_native_check_registration as native


def token(**options):
    value = dict(schema=1, complete=True, code_roots=True, pins={'root': [1, 2]},
                 cursor=50, next_cursor=100000, events=[[1, 49, 2, '/overlap']], unchanged=True)
    return dict(value, **options)


class Checkpoints(unittest.TestCase):
    def test_exact_history_only(self):
        old = token()
        for change in [dict(unchanged=False), dict(complete=False), dict(cursor=20),
                       dict(next_cursor=49), dict(next_cursor=50), dict(next_cursor=100), dict(pins={'other': [1, 2]}),
                       dict(code_roots=False), dict(events=[[1]])]:
            out = {}
            with patch.object(journal, 'query', return_value=token(**change)):
                journal.unchanged(old, ['root'], code_roots=True, renewal=out)
            self.assertEqual(out, {})
        with patch.object(journal, 'query', return_value=token()):
            out = {}
            self.assertTrue(journal.unchanged(old, ['root'], code_roots=True, renewal=out))
            self.assertEqual(out, journal.checkpoint(token()))
            self.assertEqual(old, token())

    def test_closure_renewal_preserves_binding_and_every_leaf(self):
        case = closure.Registration()
        case.setUp()
        try:
            case.u.stop()
            with patch.object(journal, 'query', return_value=token()):
                case.admit()
                path, = case.reg.glob('*.json')
                before = json.loads(path.read_text())['body']
                self.assertTrue(case.admit().validation_work['journal_reused'])
                after = json.loads(path.read_text())['body']
                self.assertEqual(after, dict(before, journal=journal.checkpoint(token())))
                saved = path.read_bytes()
                # New history appeared during the final check. No new cursor.
                with patch.object(journal, 'query', side_effect=[
                        token(cursor=100000, next_cursor=200000), None]):
                    case.admit()
                self.assertEqual(saved, path.read_bytes())
        finally:
            case.tearDown()

    def test_native_reuse_keeps_signature_and_edge(self):
        case = native.NativeRegistration()
        case.setUp()
        try:
            case.u.stop()
            with patch.object(journal, 'query', return_value=token()):
                result = case.run_case()
                path, = (case.work/'native-code-checks').glob('*.json')
                original = json.loads(path.read_text())['body']
                self.assertEqual(result, case.run_case())
                self.assertEqual(case.calls, 1)
                current = json.loads(path.read_text())['body']
                self.assertEqual(current, dict(original, journal=journal.checkpoint(token())))
            # A closing change invalidates native reuse and forces resolution.
            with patch.object(journal, 'query', side_effect=[
                    token(cursor=100000, next_cursor=200000), token(unchanged=False), None]):
                self.assertEqual(result, case.run_case())
            self.assertEqual(case.calls, 2)
            self.assertEqual(current, json.loads(path.read_text())['body'])
        finally:
            case.tearDown()

    def test_only_reviewed_receipt_code_preserves_completed_schedule(self):
        import hashlib
        from pathlib import Path
        import code_registration
        import quick_restart_preparation as quick
        current = hashlib.sha256(Path(code_registration.__file__).read_bytes()).hexdigest()
        key = 'code_registration.py'
        prior = quick.REVIEWED_EVENT_READER_ALIASES[key, current]
        self.assertEqual(quick._gpu_tool_identity(key, current), prior)
        self.assertEqual(quick._gpu_tool_identity(key, '0'*64), '0'*64)
        self.assertEqual(quick._gpu_tool_identity('unrelated.py', current), current)
