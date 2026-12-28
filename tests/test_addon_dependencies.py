import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile


SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
BP, RP = "behavior_packs", "resource_packs"
VERSION = [1, 0, 3]


def uid(number):
    return str(uuid.UUID(int=number))


def pack(number, kind, deps=(), *, wrong_version=False, native=False):
    dependencies = [{"uuid": uid(d), "version": [9, 0, 0] if wrong_version else VERSION} for d in deps]
    if native:
        dependencies.append({"module_name": "@minecraft/server", "version": "2.8.0"})
    manifest = {
        "format_version": 2,
        "header": {"name": "fixture", "uuid": uid(number), "version": VERSION,
                   "min_engine_version": [1, 26, 0]},
        "modules": [{"type": "data" if kind == BP else "resources", "uuid": uid(number + 100),
                     "version": VERSION}],
        "dependencies": dependencies,
    }
    return kind, uid(number), json.dumps(manifest).encode("utf-8")


class DependencyChecks(unittest.TestCase):
    def run_tool(self, root, filename, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / filename), *map(str, args)],
                              cwd=root, capture_output=True, text=True, check=False)

    def run_case(self, packs, *, error=None, order=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            archive = root / "fixture.mcaddon"
            direct = root / "direct"
            with zipfile.ZipFile(archive, "w") as z:
                for index, (kind, pack_id, manifest) in enumerate(packs):
                    z.writestr(f"pack-{index}/manifest.json", manifest)
                    # Validate this separately unpacked fixture even if staging rejects.
                    folder = direct / kind / pack_id
                    folder.mkdir(parents=True)
                    (folder / "manifest.json").write_bytes(manifest)
            staged = root / "staged"
            result = self.run_tool(root, "stage-addons.py", "--archive", archive, "--sha256",
                                   hashlib.sha256(archive.read_bytes()).hexdigest(), "--output", staged)
            offline_world = root / "offline-world"
            offline_world.mkdir()
            validated = self.run_tool(root, "validate-addons.py", direct, "--world", offline_world)
            if error:
                for report in (result, validated):
                    self.assertEqual(report.returncode, 1, report.stdout + report.stderr)
                    self.assertIn(error, report.stderr)
                self.assertFalse(staged.exists())
                self.assertEqual(list(offline_world.iterdir()), [])
                return
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(validated.returncode, 0, validated.stderr)
            for kind, pack_id, manifest in packs:
                self.assertEqual((staged / kind / pack_id / "manifest.json").read_bytes(), manifest)
            roundtrip = self.run_tool(root, "validate-addons.py", staged)
            self.assertEqual(roundtrip.returncode, 0, roundtrip.stderr)
            self.assertEqual(roundtrip.stdout.splitlines(), validated.stdout.splitlines()[:len(packs)])
            self.assertEqual([line.split(": ")[1].split()[0] for line in roundtrip.stdout.splitlines()],
                             [uid(number) for number in order])
            for kind, filename in ((BP, "world_behavior_packs.json"), (RP, "world_resource_packs.json")):
                expected = [{"pack_id": uid(number), "version": VERSION} for number in order
                            if (kind, uid(number)) in [(k, u) for k, u, _ in packs]]
                self.assertEqual(json.loads((offline_world / filename).read_text()), expected)

    def test_reciprocal_companion_pair_keeps_manifests(self):
        bp, rp = pack(1, BP, [2], native=True), pack(2, RP, [1])
        for packs in ([bp, rp], [rp, bp]):
            with self.subTest(first=packs[0][0]):
                self.run_case(packs, order=[2, 1])

    def test_unrelated_pack_and_two_independent_pairs(self):
        self.run_case([pack(1, BP, [3]), pack(2, BP, [4]), pack(3, RP, [1]),
                       pack(4, RP, [2]), pack(5, BP)], order=[3, 1, 4, 2, 5])

    def test_acyclic_dependencies_keep_order(self):
        self.run_case([pack(1, BP, [2]), pack(2, RP, [3]), pack(3, RP)], order=[3, 2, 1])

    def test_dependent_after_reciprocal_pair(self):
        self.run_case([pack(1, BP, [2]), pack(2, BP, [3]), pack(3, RP, [2])], order=[3, 2, 1])

    def test_invalid_dependencies_remain_rejected(self):
        cases = [
            ("self", [pack(1, BP, [1]), pack(2, RP)], "depends on itself"),
            ("missing", [pack(1, BP, [2]), pack(3, RP)], "depends on missing pack"),
            ("version", [pack(1, BP, [2]), pack(2, RP, [1], wrong_version=True)], "requires"),
            ("same-BP", [pack(1, BP, [2]), pack(2, BP, [1])], "dependency cycle"),
            ("same-RP", [pack(1, BP), pack(2, RP, [3]), pack(3, RP, [2])], "dependency cycle"),
            ("three-cycle", [pack(1, BP, [2]), pack(2, RP, [3]), pack(3, BP, [1])], "dependency cycle"),
            ("overlapping", [pack(1, BP, [2, 3]), pack(2, RP, [1]), pack(3, RP, [1])], "dependency cycle"),
            ("additional-external", [pack(1, BP, [2, 3]), pack(2, RP, [1]), pack(3, BP)], "dependency cycle"),
            ("duplicate-edge", [pack(1, BP, [2, 2]), pack(2, RP, [1])], "dependency cycle"),
        ]
        for name, packs, error in cases:
            with self.subTest(name=name):
                self.run_case(packs, error=error)
