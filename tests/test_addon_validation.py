import json
import pathlib
import tempfile
import unittest
from unittest import mock
from importlib.machinery import SourceFileLoader
import importlib.util

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("addon_validator", ROOT / "scripts" / "validate-addons.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class AddonValidationTests(unittest.TestCase):
    def test_valid_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for kind, typ, uid in (
                ("behavior_packs", "data", "11111111-1111-1111-1111-111111111111"),
                ("resource_packs", "resources", "22222222-2222-2222-2222-222222222222"),
            ):
                folder = root / kind / uid
                folder.mkdir(parents=True)
                (folder / "manifest.json").write_text(json.dumps({
                    "format_version": 2, "header": {"name": "x", "min_engine_version": [1, 20, 0], "uuid": uid, "version": [1, 0, 1]},
                    "modules": [{"type": typ, "uuid": "33333333-3333-3333-3333-333333333333" if typ == "data" else "44444444-4444-4444-4444-444444444444", "version": [1, 0, 0]}]
                }))
            self.assertEqual(len(module.inspect(root)), 2)

    def test_reject_bad_uuid(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / "behavior_packs" / "bad"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text(json.dumps({
                "format_version": 2, "header": {"name": "x", "min_engine_version": [1, 20, 0], "uuid": "invalid", "version": [1, 0, 0]},
                "modules": [{"type": "data", "uuid": "33333333-3333-3333-3333-333333333333", "version": [1, 0, 0]}]
            }))
            with self.assertRaises(ValueError):
                module.inspect(pathlib.Path(tmp))

    def test_activation_rolls_back_if_second_write_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            uid = "11111111-1111-1111-1111-111111111111"
            pack = root / "staged" / "behavior_packs" / uid
            pack.mkdir(parents=True)
            (pack / "manifest.json").write_text(json.dumps({
                "format_version": 2,
                "header": {"name": "test", "min_engine_version": [1, 20, 0],
                           "uuid": uid, "version": [1, 0, 0]},
                "modules": [{"type": "data", "uuid": "33333333-3333-3333-3333-333333333333",
                             "version": [1, 0, 0]}]
            }))
            world = root / "world"
            world.mkdir()
            actual_open = pathlib.Path.open
            def fail_second(path, *args, **kwargs):
                if path.name == "world_resource_packs.json":
                    raise OSError("simulated disk failure")
                return actual_open(path, *args, **kwargs)
            with mock.patch.object(module.sys, "argv", ["validate-addons.py", str(root / "staged"), "--world", str(world)]):
                with mock.patch.object(pathlib.Path, "open", autospec=True, side_effect=fail_second):
                    with self.assertRaises(OSError):
                        module.main()
            self.assertFalse((world / "world_behavior_packs.json").exists())
            self.assertFalse((world / "world_resource_packs.json").exists())
