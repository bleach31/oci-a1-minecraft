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


def prepare(source, staged, target, world):
    # Check for symlinks before resolve(): a resolved path is never a symlink,
    # so checking afterwards would silently accept linked roots.
    if pathlib.Path(source).is_symlink() or pathlib.Path(staged).is_symlink():
        raise ValueError("source and staging roots must not be symbolic links")
    source, staged, target = (pathlib.Path(p).resolve() for p in (source, staged, target))
    if not source.is_dir() or not staged.is_dir():
        raise ValueError("source server and staged pack directory must exist")
    if target.exists() or target.is_symlink():
        raise ValueError("target must be a new path")
    if target == source or target == staged or source in target.parents or staged in target.parents:
        raise ValueError("target must be outside source and staging trees")
    if not world or pathlib.Path(world).name != world or world in (".", ".."):
        raise ValueError("world must be a single directory name")
    world_dir = source / "worlds" / world
    if not world_dir.is_dir() or world_dir.is_symlink():
        raise ValueError("source world missing or symbolic link")
    for item in staged.rglob("*"):
        if item.is_symlink():
            raise ValueError("symbolic links are not allowed in staged packs")
    packs = load_validator().inspect(staged)
    if not packs or not any(k == "behavior_packs" for k, _, _, _ in packs):
        raise ValueError("at least one behavior pack is required")
    for kind in KINDS:
        for item in (staged / kind).iterdir() if (staged / kind).exists() else ():
            if item.is_symlink():
                raise ValueError("symbolic links are not allowed in staged packs")
        activation = world_dir / ACTIVATION[kind]
        if activation.exists() or activation.is_symlink():
            raise ValueError("source world already has pack activation; refusing to replace")
    # Refuse symlinks in the copied world: writing activation through a link
    # could otherwise escape the isolated output tree.
    for item in world_dir.rglob("*"):
        if item.is_symlink():
            raise ValueError("symbolic links are not allowed in the selected world")
    # Source is never written. Copy the complete server to a new location to
    # preserve server settings, then modify only the copy.
    try:
        shutil.copytree(source, target, symlinks=True)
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
        print("Run with a separate server port and no live service; no source files changed.")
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
    args = parser.parse_args()
    prepare(args.server, args.staged, args.output, args.world)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print("test-world preparation failed:", exc, file=sys.stderr)
        sys.exit(1)
