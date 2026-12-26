import hashlib
import io
import json
import pathlib
import tempfile
import unittest
import zipfile
import importlib.util

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("stage_addons", ROOT / "scripts" / "stage-addons.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

def make_pack(uid, path="manifest.json"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(path, json.dumps({"header":{"uuid":uid,"version":[1,0,0]},"modules":[{"type":"data"}]}))
    return out.getvalue()

class StageTests(unittest.TestCase):
    def test_stage_mcaddon(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            nested = make_pack("11111111-1111-1111-1111-111111111111")
            archive = root / "test.mcaddon"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("pack.mcpack", nested)
            target = root / "staged"
            mod.stage([archive], target, [hashlib.sha256(archive.read_bytes()).hexdigest()])
            self.assertTrue((target / "behavior_packs" / "11111111-1111-1111-1111-111111111111" / "manifest.json").exists())

    def test_reject_checksum_without_writing(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            archive = root / "test.mcpack"
            archive.write_bytes(make_pack("11111111-1111-1111-1111-111111111111"))
            target = root / "staged"
            with self.assertRaises(ValueError):
                mod.stage([archive], target, ["0"*64])
            self.assertFalse(target.exists())

    def test_reject_traversal(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("manifest.json", json.dumps({"header":{"uuid":"11111111-1111-1111-1111-111111111111","version":[1,0,0]},"modules":[{"type":"data"}]}))
            z.writestr("../escape", "x")
        with self.assertRaises(ValueError):
            mod.extract_pack(out.getvalue())
