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
        z.writestr(path, json.dumps({"format_version":2,"header":{"name":"x","min_engine_version":[1,20,0],"uuid":uid,"version":[1,0,0]},"modules":[{"type":"data","uuid":"55555555-5555-5555-5555-555555555555","version":[1,0,0]}]}))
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
            z.writestr("manifest.json", json.dumps({"format_version":2,"header":{"name":"x","min_engine_version":[1,20,0],"uuid":"11111111-1111-1111-1111-111111111111","version":[1,0,0]},"modules":[{"type":"data","uuid":"55555555-5555-5555-5555-555555555555","version":[1,0,0]}]}))
            z.writestr("../escape", "x")
        with self.assertRaises(ValueError):
            mod.extract_pack(out.getvalue())

    def test_reject_symlink(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("manifest.json", json.dumps({"format_version":2,"header":{"name":"x","min_engine_version":[1,20,0],"uuid":"11111111-1111-1111-1111-111111111111","version":[1,0,0]},"modules":[{"type":"data","uuid":"55555555-5555-5555-5555-555555555555","version":[1,0,0]}]}))
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            z.writestr(info, "manifest.json")
        with self.assertRaises(ValueError):
            mod.extract_pack(out.getvalue())

    def test_reject_duplicate_uuid(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            archive1 = root / "one.mcpack"
            archive2 = root / "two.mcpack"
            payload = make_pack("11111111-1111-1111-1111-111111111111")
            archive1.write_bytes(payload)
            archive2.write_bytes(payload)
            target = root / "staged"
            digest = hashlib.sha256(payload).hexdigest()
            with self.assertRaises(ValueError):
                mod.stage([archive1, archive2], target, [digest, digest])
            self.assertFalse(target.exists())

class VerifiedLockTests(unittest.TestCase):
    def test_repository_lock_is_accepted_by_staging(self):
        lock_path = ROOT / "config" / "addons.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        if lock["status"] == "pending-archive-verification":
            self.skipTest("The repository lock is awaiting archive verification")
        self.assertEqual(lock["status"], "verified")
        packs = []
        hashes = []
        for addon in lock["addons"]:
            hashes.append(addon["sha256"])
            for key, version_key, kind in (
                ("behavior_pack_uuid", "behavior_pack_version", "behavior_packs"),
                ("resource_pack_uuid", "resource_pack_version", "resource_packs"),
            ):
                if addon.get(key):
                    version = addon.get(version_key) or addon["version"]
                    if isinstance(version, str):
                        version = [int(part) for part in version.split(".")]
                    packs.append((kind, addon[key].lower(), version, {}, [], [], []))
        mod.check_lock(lock_path, packs, hashes)

    def test_verified_lock_happy_path(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            archive = root / "test.mcpack"
            archive.write_bytes(make_pack("11111111-1111-1111-1111-111111111111"))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            lock = root / "addons.lock.json"
            lock.write_text(json.dumps({"schema_version": 1, "status": "verified", "addons": [{
                "id": "x", "version": "1.0.0", "sha256": digest,
                "behavior_pack_uuid": "11111111-1111-1111-1111-111111111111",
                "resource_pack_uuid": None,
                "behavior_pack_version": None, "resource_pack_version": None}]}))
            target = root / "staged"
            mod.stage([archive], target, [digest], lock)
            self.assertTrue((target / "behavior_packs" / "11111111-1111-1111-1111-111111111111").is_dir())


class FolderStyleTests(unittest.TestCase):
    def test_folder_style_mcaddon(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            archive = root / "folder.mcaddon"
            def manifest(uid, typ, mod):
                return json.dumps({"format_version": 2, "header": {"name": "x", "min_engine_version": [1, 20, 0], "uuid": uid, "version": [1, 0, 0]}, "modules": [{"type": typ, "uuid": mod, "version": [1, 0, 0]}]})
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("mypack_BP/manifest.json", manifest("11111111-1111-1111-1111-111111111111", "data", "33333333-3333-3333-3333-333333333333"))
                z.writestr("mypack_BP/items/x.json", "{}")
                z.writestr("mypack_RP/manifest.json", manifest("22222222-2222-2222-2222-222222222222", "resources", "44444444-4444-4444-4444-444444444444"))
            target = root / "staged"
            mod.stage([archive], target, [hashlib.sha256(archive.read_bytes()).hexdigest()])
            self.assertTrue((target / "behavior_packs" / "11111111-1111-1111-1111-111111111111" / "items" / "x.json").exists())
            self.assertTrue((target / "resource_packs" / "22222222-2222-2222-2222-222222222222" / "manifest.json").exists())
