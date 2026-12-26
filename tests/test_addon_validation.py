import json
import pathlib
import tempfile
import unittest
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
