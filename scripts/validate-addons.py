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
            if not path.is_dir():
                continue
            manifest = path / "manifest.json"
            if not manifest.is_file():
                raise ValueError(f"missing manifest: {manifest}")
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
            header = data.get("header", {})
            uid, version = header.get("uuid"), header.get("version")
            if not isinstance(uid, str) or not UUID.fullmatch(uid):
                raise ValueError(f"invalid UUID: {manifest}")
            if not isinstance(version, list) or len(version) != 3 or any(type(v) is not int or v < 0 for v in version):
                raise ValueError(f"invalid version: {manifest}")
            modules = data.get("modules", [])
            expected = "data" if kind == "behavior_packs" else "resources"
            if not any(m.get("type") == expected for m in modules if isinstance(m, dict)):
                raise ValueError(f"missing {expected} module: {manifest}")
            found.append((kind, uid.lower(), version, path.name))
    ids = [x[1] for x in found]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate pack UUID")
    return found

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
        filenames = ("world_behavior_packs.json", "world_resource_packs.json")
        targets = [args.world / filename for filename in filenames]
        # Preflight both outputs before writing either, preventing partial activation.
        if any(target.exists() or target.is_symlink() for target in targets):
            raise ValueError("refusing to overwrite existing activation")
        written = []
        try:
            for kind, target in zip(("behavior_packs", "resource_packs"), targets):
                payload = [{"pack_id": uid, "version": version} for k, uid, version, _ in packs if k == kind]
                with target.open("x", encoding="utf-8") as output:
                    output.write(json.dumps(payload, indent=2) + "\n")
                written.append(target)
                print(f"created {target}")
        except BaseException:
            for target in written:
                target.unlink()
            raise

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"addon validation failed: {exc}", file=sys.stderr)
        sys.exit(1)
