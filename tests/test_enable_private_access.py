import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("enable_private_access", ROOT / "scripts/enable-private-access.py")
mod = importlib.util.module_from_spec(spec)
with mock.patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    spec.loader.exec_module(mod)


class InitialAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.server = self.root / "server"
        self.server.mkdir()
        self.properties = self.server / "server.properties"
        self.allowlist = self.server / "allowlist.json"
        self.tags = self.root / "tags.txt"
        self.properties.write_bytes(b"# preserve all other bytes\r\nonline-mode=true\r\n"
                                   b"allow-list=false\r\nserver-port=19132\r\ntransport=nethernet\r\n"
                                   b"level-name=Synthetic world\r\n")
        self.allowlist.write_bytes(b"[]\n")
        self.tags.write_text("Synthetic A\nSynthetic B\n")
        self.old = mod.snapshot(self.server)
        self.service = self.enterContext(mock.patch.object(mod, "service_action"))
        self.enterContext(mock.patch.object(mod, "require_service"))
        self.enterContext(mock.patch.object(mod, "require_maintenance"))
        self.live = self.enterContext(mock.patch.object(mod.hub, "read_local_capability", return_value={"players": 0}))

    def test_apply_verified_and_backup_exact(self):
        expected = mod.candidates(self.old, self.tags.read_bytes())
        backup = mod.enable_initial(self.server, self.tags)
        self.assertEqual(mod.snapshot(backup), self.old)
        self.assertEqual(mod.snapshot(self.server), expected)
        self.assertEqual(self.properties.read_bytes(),
                         self.old["server.properties"][0].replace(b"allow-list=false", b"allow-list=true"))
        self.assertEqual(json.loads((backup / "manifest.json").read_text()),
                         {"before": mod.hashes(self.old), "after": mod.hashes(expected)})
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("start")])

    def test_invalid_plan_cannot_stop_or_write(self):
        for props, allow, tags in [
            (self.old["server.properties"][0], b"[]", "Synthetic A \n"),
            (self.old["server.properties"][0], b"[]", "Synthetic A\nsynthetic a\n"),
            (self.old["server.properties"][0], b"[]", " \n"),
            (self.old["server.properties"][0].replace(b"online-mode=true", b"online-mode=false"), b"[]", "A\n"),
            (self.old["server.properties"][0] + b"allow-list=false\n", b"[]", "A\n"),
            (self.old["server.properties"][0], b'[{"name":"Existing"}]', "A\n"),
        ]:
            with self.subTest(props=props, allow=allow, tags=tags):
                self.properties.write_bytes(props)
                self.allowlist.write_bytes(allow)
                self.tags.write_text(tags)
                before = mod.snapshot(self.server)
                with self.assertRaises(ValueError):
                    mod.enable_initial(self.server, self.tags)
                self.assertEqual(mod.snapshot(self.server), before)
                self.service.assert_not_called()
                self.assertFalse(list(self.root.glob("allowlist-before.*")))

    def test_nonempty_or_unavailable_live_count_does_not_stop(self):
        self.live.return_value = {"players": 1}
        with self.assertRaises(ValueError):
            mod.enable_initial(self.server, self.tags)
        self.live.side_effect = OSError("synthetic capability unavailable")
        with self.assertRaises(OSError):
            mod.enable_initial(self.server, self.tags)
        self.service.assert_not_called()
        self.assertEqual(mod.snapshot(self.server), self.old)
        self.assertFalse(list(self.root.glob("allowlist-before.*")))

    def test_tag_change_after_stop_prevents_all_writes(self):
        def during_stop(action):
            if action == "stop":
                self.tags.write_text("Synthetic A\nSynthetic A\n")
        self.service.side_effect = during_stop
        with self.assertRaises(ValueError):
            mod.enable_initial(self.server, self.tags)
        self.assertEqual(mod.snapshot(self.server), self.old)
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("start")])
        self.assertFalse(list(self.root.glob("allowlist-before.*")))

    def test_old_file_change_after_stop_is_not_overwritten(self):
        changed = self.old["server.properties"][0] + b"# external change\r\n"
        def during_stop(action):
            if action == "stop":
                self.properties.write_bytes(changed)
        self.service.side_effect = during_stop
        with self.assertRaises(ValueError):
            mod.enable_initial(self.server, self.tags)
        self.assertEqual(self.properties.read_bytes(), changed)
        self.assertEqual(self.allowlist.read_bytes(), self.old["allowlist.json"][0])
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("start")])

    def test_incomplete_backup_is_never_restored_or_applied(self):
        with mock.patch.object(mod, "backup_access", side_effect=OSError("synthetic disk failure")):
            with mock.patch.object(mod, "atomic_write") as write:
                with self.assertRaises(OSError):
                    mod.enable_initial(self.server, self.tags)
                write.assert_not_called()
        self.assertEqual(mod.snapshot(self.server), self.old)
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("start")])

    def test_second_write_failure_restores_both(self):
        actual = mod.atomic_write
        failed = False
        def once(path, record):
            nonlocal failed
            if path == self.properties and not failed:
                failed = True
                raise OSError("synthetic replacement failure")
            actual(path, record)
        with mock.patch.object(mod, "atomic_write", side_effect=once):
            with self.assertRaises(OSError):
                mod.enable_initial(self.server, self.tags)
        self.assertEqual(mod.snapshot(self.server), self.old)
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("stop"), mock.call("start")])

    def test_failed_restore_does_not_restart_mixed_configuration(self):
        actual = mod.atomic_write
        def fail_props(path, record):
            if path == self.properties:
                raise OSError("synthetic restore failure")
            actual(path, record)
        with mock.patch.object(mod, "atomic_write", side_effect=fail_props):
            with self.assertRaisesRegex(RuntimeError, "keep BDS stopped"):
                mod.enable_initial(self.server, self.tags)
        self.assertEqual(self.service.call_args_list, [mock.call("stop"), mock.call("stop")])
        backup = next(self.root.glob("allowlist-before.*"))
        self.assertEqual(mod.snapshot(backup), self.old)


if __name__ == "__main__":
    unittest.main()
