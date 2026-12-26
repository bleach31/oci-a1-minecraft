#!/usr/bin/env python3
"""Validate unpacked Bedrock addon packs without modifying a running server."""
import argparse
import json
import pathlib
import re
import sys

UUID = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")

def inspect(root: pathlib.Path):
    found = []
    for kind in ("behavior_packs", "resource_packs"):
        folder = root / kind
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.is_symlink():
                raise ValueError(f"symbolic link pack rejected: {path}")
            if not path.is_dir():
                raise ValueError(f"unexpected non-directory entry in {kind}: {path.name}")
            manifest = path / "manifest.json"
            if not manifest.is_file():
                raise ValueError(f"missing manifest: {manifest}")
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError(f"manifest must be a JSON object: {manifest}")
            header = data.get("header", {})
            if not isinstance(header, dict):
                raise ValueError(f"manifest header must be an object: {manifest}")
            uid, version = header.get("uuid"), header.get("version")
            if not isinstance(uid, str) or not UUID.fullmatch(uid):
                raise ValueError(f"invalid UUID: {manifest}")
            if not isinstance(version, list) or len(version) != 3 or any(type(v) is not int or v < 0 for v in version):
                raise ValueError(f"invalid version: {manifest}")
            modules = data.get("modules", [])
            expected = {"data", "script"} if kind == "behavior_packs" else {"resources"}
            if not any(m.get("type") in expected for m in modules if isinstance(m, dict)):
                raise ValueError(f"missing {'/'.join(sorted(expected))} module: {manifest}")
            if path.name.lower() != uid.lower():
                raise ValueError(f"pack folder must be named by its UUID: {path} (manifest {uid})")
            deps = data.get("dependencies", [])
            dep_uuids = [d["uuid"].lower() for d in deps
                         if isinstance(d, dict) and isinstance(d.get("uuid"), str)]
            found.append((kind, uid.lower(), version, path.name, dep_uuids))
    ids = [x[1] for x in found]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate pack UUID")
    for kind, uid, version, name, dep_uuids in found:
        for dep in dep_uuids:
            if dep not in ids:
                raise ValueError(f"pack {uid} depends on missing pack {dep}")
    return [(k, u, v, n) for k, u, v, n, _ in found]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pack_root", type=pathlib.Path, help="staged root containing behavior_packs and resource_packs")
    parser.add_argument("--world", type=pathlib.Path, help="write activation JSON only to an OFFLINE test world")
    args = parser.parse_args()
    packs = inspect(args.pack_root)
    if not packs:
        raise ValueError("no packs found")
    for kind, uid, version, name in packs:
        print(f"{kind}/{name}: {uid} {version}")
    if args.world:
        if not args.world.is_dir():
            raise ValueError("test world directory must already exist")
        # Check both targets before writing either, so a refusal cannot
        # leave a half-written activation behind.
        plan = []
        for kind, filename in (("behavior_packs", "world_behavior_packs.json"), ("resource_packs", "world_resource_packs.json")):
            target = args.world / filename
            if target.exists() or target.is_symlink():
                raise ValueError(f"refusing to overwrite existing activation: {target}")
            payload = [{"pack_id": uid, "version": version} for k, uid, version, _ in packs if k == kind]
            plan.append((target, payload))
        for target, payload in plan:
            target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            print(f"created {target}")

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"addon validation failed: {exc}", file=sys.stderr)
        sys.exit(1)
