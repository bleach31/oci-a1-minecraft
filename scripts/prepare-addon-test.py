#!/usr/bin/env python3
"""Prepare a NEW offline test BDS server directory; never modify the source."""
import argparse
import importlib.util
import json
import pathlib
import shutil
import sys

KINDS = ("behavior_packs", "resource_packs")
ACTIVATION = {"behavior_packs": "world_behavior_packs.json", "resource_packs": "world_resource_packs.json"}


def load_validator():
    spec = importlib.util.spec_from_file_location("validate_addons", pathlib.Path(__file__).with_name("validate-addons.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare(source, staged, target, world, port=19142):
    # Check for symlinks before resolve(): a resolved path is never a symlink,
    # so checking afterwards would silently accept linked roots.
    if (pathlib.Path(source).is_symlink() or pathlib.Path(staged).is_symlink()
            or pathlib.Path(target).is_symlink()):
        raise ValueError("source, staging and target roots must not be symbolic links")
    source, staged, target = (pathlib.Path(p).resolve() for p in (source, staged, target))
    if not source.is_dir() or not staged.is_dir():
        raise ValueError("source server and staged pack directory must exist")
    if target.exists() or target.is_symlink():
        raise ValueError("target must be a new path")
    if target == source or target == staged or source in target.parents or staged in target.parents:
        raise ValueError("target must be outside source and staging trees")
    if (not world or pathlib.Path(world).name != world or world in (".", "..")
            or any(c in world for c in "\n\r;=\t\\/:*?\"<>|") or any(ord(c) < 32 for c in world)
            or world != world.strip()):
        raise ValueError("world must be a single directory name")
    world_dir = source / "worlds" / world
    if not world_dir.is_dir() or world_dir.is_symlink():
        raise ValueError("source world missing or symbolic link")
    for item in staged.rglob("*"):
        if item.is_symlink():
            raise ValueError("symbolic links are not allowed in staged packs")
    packs = load_validator().inspect(staged)
    staged_uuids = {uid for _, uid, _, _ in packs}
    for kind in KINDS:
        kind_dir = source / kind
        if kind_dir.is_dir():
            for entry in kind_dir.iterdir():
                if entry.name.lower() in staged_uuids:
                    raise ValueError(f"source already contains staged pack: {entry}")
                manifest = entry / "manifest.json"
                if entry.is_dir() and manifest.is_file():
                    if manifest.stat().st_size > 16 * 1024 * 1024:
                        raise ValueError(f"source pack manifest too large: {manifest}")
                    try:
                        existing = json.loads(manifest.read_text(encoding="utf-8-sig"))
                        existing_uuid = str(existing.get("header", {}).get("uuid", "")).lower()
                    except (ValueError, AttributeError, RecursionError):
                        existing_uuid = ""
                    if existing_uuid in staged_uuids:
                        raise ValueError(f"source already contains staged pack UUID: {entry}")
    if not packs or not any(k == "behavior_packs" for k, _, _, _ in packs):
        raise ValueError("at least one behavior pack is required")
    for kind in KINDS:
        world_packs = world_dir / kind
        if world_packs.is_dir() and any(world_packs.iterdir()):
            raise ValueError("source world already contains world-local packs; refusing")
        for item in (staged / kind).iterdir() if (staged / kind).exists() else ():
            if item.is_symlink():
                raise ValueError("symbolic links are not allowed in staged packs")
        activation = world_dir / ACTIVATION[kind]
        if activation.exists() or activation.is_symlink():
            raise ValueError("source world already has pack activation; refusing to replace")
    # Refuse symlinks anywhere in the source tree: copytree(symlinks=True)
    # would otherwise let activation/pack writes escape through a linked
    # worlds/ or behavior_packs/ into the live server.
    for item in source.rglob("*"):
        if item.is_symlink():
            raise ValueError(f"symbolic links are not allowed in the source tree: {item}")
    if not isinstance(port, int) or not 1024 <= port <= 65534:
        raise ValueError("test port must be between 1024 and 65534")
    if port in (19131, 19132, 19133):
        raise ValueError("test port must differ from the production ports 19132/19133")
    # Source is never written. Copy the complete server to a new location to
    # preserve server settings, then modify only the copy.
    try:
        shutil.copytree(source, target, symlinks=False)
        # Point the copy at the test world on non-production ports, so the
        # activated world is the one actually loaded and the live server's
        # ports are never contended.
        props = target / "server.properties"
        if not props.is_file():
            raise ValueError("source server.properties missing")
        lines, seen = [], set()
        for line in props.read_text(encoding="utf-8-sig").splitlines():
            key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
            if key == "level-name":
                line, seen = f"level-name={world}", seen | {key}
            elif key == "server-port":
                line, seen = f"server-port={port}", seen | {key}
            elif key == "server-portv6":
                line, seen = f"server-portv6={port + 1}", seen | {key}
            elif key == "server-udp-ports":
                continue
            elif key == "enable-lan-visibility":
                line, seen = "enable-lan-visibility=false", seen | {key}
            lines.append(line)
        for key, value in (("level-name", world), ("server-port", port),
                           ("server-portv6", port + 1), ("enable-lan-visibility", "false")):
            if key not in seen:
                lines.append(f"{key}={value}")
        props.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for kind in KINDS:
            dst = target / kind
            dst.mkdir(exist_ok=True)
            for k, uid, version, name in packs:
                if k != kind:
                    continue
                origin = staged / kind / name
                if origin.is_symlink():
                    raise ValueError("pack source symlink rejected")
                destination = dst / name
                if destination.exists() or destination.is_symlink():
                    raise ValueError("pack destination collision: " + str(destination))
                shutil.copytree(origin, destination, symlinks=False)
            payload = [{"pack_id": uid, "version": version} for k, uid, version, _ in packs if k == kind]
            (target / "worlds" / world / ACTIVATION[kind]).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print("Prepared offline test server:", target)
        print("Test world:", world)
        print(f"level-name={world}, ports {port}/{port + 1}; no source files changed.")
    except BaseException:
        if target.exists():
            shutil.rmtree(target)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", type=pathlib.Path, required=True, help="existing OFFLINE server directory")
    parser.add_argument("--staged", type=pathlib.Path, required=True, help="validated addon staging directory")
    parser.add_argument("--output", type=pathlib.Path, required=True, help="NEW independent test server directory")
    parser.add_argument("--world", required=True, help="existing world directory name to copy")
    parser.add_argument("--port", type=int, default=19142, help="test server IPv4 port (v6 is port+1); must differ from production 19132/19133")
    args = parser.parse_args()
    prepare(args.server, args.staged, args.output, args.world, args.port)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, json.JSONDecodeError, RecursionError) as exc:
        print("test-world preparation failed:", exc, file=sys.stderr)
        sys.exit(1)
