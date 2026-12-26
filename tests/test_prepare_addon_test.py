import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prepare_addon_test", ROOT / "scripts" / "prepare-addon-test.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
UID = "11111111-1111-1111-1111-111111111111"


class PrepareAddonTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.source = self.root / "server"
        (self.source / "worlds" / "MyWorld").mkdir(parents=True)
        (self.source / "worlds" / "MyWorld" / "level.dat").write_bytes(b"original")
        (self.source / "server.properties").write_text(
            "level-name=Bedrock level\nserver-port=19132\nserver-portv6=19133\n")
        self.staged = self.root / "staged"
        pack = self.staged / "behavior_packs" / UID
        pack.mkdir(parents=True)
        (pack / "manifest.json").write_text(json.dumps({
            "format_version": 2, "header": {"name": "x", "min_engine_version": [1, 20, 0], "uuid": UID, "version": [1, 0, 0]},
            "modules": [{"type": "data", "uuid": "66666666-6666-6666-6666-666666666666", "version": [1, 0, 0]}]
        }))
        self.target = self.root / "test-server"

    def test_prepare_without_mutating_source(self):
        mod.prepare(self.source, self.staged, self.target, "MyWorld")
        self.assertFalse((self.source / "worlds" / "MyWorld" / "world_behavior_packs.json").exists())
        self.assertEqual((self.source / "worlds" / "MyWorld" / "level.dat").read_bytes(), b"original")
        self.assertEqual(json.loads((self.target / "worlds" / "MyWorld" / "world_behavior_packs.json").read_text()), [{"pack_id": UID, "version": [1, 0, 0]}])
        self.assertEqual(json.loads((self.target / "worlds" / "MyWorld" / "world_resource_packs.json").read_text()), [])
        props = (self.target / "server.properties").read_text()
        self.assertIn("level-name=MyWorld", props)
        self.assertIn("server-port=19142", props)
        self.assertIn("server-portv6=19143", props)
        self.assertIn("enable-lan-visibility=false", props)
        self.assertTrue((self.target / "behavior_packs" / UID / "manifest.json").exists())

    def test_reject_existing_target(self):
        self.target.mkdir()
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.target, "MyWorld")

    def test_reject_existing_activation(self):
        (self.source / "worlds" / "MyWorld" / "world_behavior_packs.json").write_text("[]")
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.target, "MyWorld")
        self.assertFalse(self.target.exists())

    def test_reject_target_inside_source(self):
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.source / "test", "MyWorld")

    def test_reject_pack_collision_and_cleanup(self):
        (self.source / "behavior_packs" / UID).mkdir(parents=True)
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.target, "MyWorld")
        self.assertFalse(self.target.exists())

    def test_reject_world_traversal(self):
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.target, "../MyWorld")

    def test_reject_staged_nested_symlink(self):
        pack = self.staged / "behavior_packs" / UID
        (pack / "external").symlink_to(self.source / "worlds", target_is_directory=True)
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.target, "MyWorld")
        self.assertFalse(self.target.exists())

    def test_reject_world_nested_symlink(self):
        (self.source / "worlds" / "MyWorld" / "external").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            mod.prepare(self.source, self.staged, self.target, "MyWorld")
        self.assertFalse(self.target.exists())
