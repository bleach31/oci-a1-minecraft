#!/usr/bin/env python3
"""Validate unpacked Bedrock addon packs without modifying a running server."""
import argparse
import json
import pathlib
import re
import sys

UUID = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")

def strict_loads(text):
    def no_dup(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key: {k}")
            obj[k] = v
        return obj
    def no_const(name):
        raise ValueError(f"invalid JSON constant: {name}")
    return json.loads(text, object_pairs_hook=no_dup, parse_constant=no_const)

def dependency_order(graph, kinds):
    """Order packs after UUID, version and self-reference checks.

    Minecraft's cooperative add-on guidelines require companion behavior
    and resource packs to depend on each other. Only an exclusive pair of
    opposite kinds is allowed: each has exactly one pack-UUID dependency,
    on its companion. Native script-module dependencies are not graph edges.
    A pair is one terminal dependency group, not a general cycle exemption.
    """
    visiting, done = set(), set()
    order = []
    def visit(node):
        if node in done:
            return
        if node in visiting:
            raise ValueError(f"dependency cycle involving pack {node}")
        deps = graph[node]
        if len(deps) == 1:
            companion = deps[0]
            if (companion != node and graph.get(companion) == [node]
                    and {kinds[node], kinds[companion]} == {"behavior_packs", "resource_packs"}):
                # Group the pair together before any packs depending on it,
                # with deterministic resource-then-behavior ordering.
                pair = sorted((node, companion), key=lambda uid: kinds[uid] != "resource_packs")
                order.extend(pair)
                done.update(pair)
                return
        visiting.add(node)
        for dep in deps:
            visit(dep)
        visiting.remove(node)
        done.add(node)
        order.append(node)
    for uid in graph:
        visit(uid)
    return order

def inspect(root: pathlib.Path):
    if root.is_dir():
        for entry in root.iterdir():
            if entry.name not in ("behavior_packs", "resource_packs"):
                raise ValueError(f"unexpected entry in pack root: {entry.name}")
    found = []
    for kind in ("behavior_packs", "resource_packs"):
        folder = root / kind
        if folder.is_symlink():
            raise ValueError(f"{kind} must not be a symbolic link")
        if folder.exists() and not folder.is_dir():
            raise ValueError(f"{kind} exists but is not a directory")
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.is_symlink():
                raise ValueError(f"symbolic link pack rejected: {path}")
            if not path.is_dir():
                raise ValueError(f"unexpected non-directory entry in {kind}: {path.name}")
            seen_components = {}
            for item in path.rglob("*"):
                rel = item.relative_to(path).as_posix()
                parts = rel.split("/")
                for i in range(1, len(parts) + 1):
                    prefix = "/".join(parts[:i])
                    folded = prefix.casefold()
                    if folded in seen_components and seen_components[folded] != prefix:
                        raise ValueError(f"case-insensitive path conflict in pack: {item}")
                    seen_components[folded] = prefix
                if item.is_symlink():
                    raise ValueError(f"symbolic link inside pack rejected: {item}")
                if not item.is_dir() and not item.is_file():
                    raise ValueError(f"special file inside pack rejected: {item}")
            manifest = path / "manifest.json"
            if not manifest.is_file():
                raise ValueError(f"missing manifest: {manifest}")
            if manifest.stat().st_size > 16 * 1024 * 1024:
                raise ValueError(f"manifest too large: {manifest}")
            data = strict_loads(manifest.read_text(encoding="utf-8-sig"))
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
            if data.get("format_version") not in (1, 2) or type(data.get("format_version")) is not int:
                raise ValueError(f"manifest format_version must be an integer: {manifest}")
            if not isinstance(header.get("name"), str) or not header["name"].strip():
                raise ValueError(f"manifest header.name is required: {manifest}")
            mev = header.get("min_engine_version")
            if not isinstance(mev, list) or len(mev) != 3 or any(type(v) is not int or v < 0 for v in mev):
                raise ValueError(f"manifest min_engine_version must be [x, y, z]: {manifest}")
            modules = data.get("modules", [])
            if not isinstance(modules, list) or not modules:
                raise ValueError(f"manifest modules must be a non-empty list: {manifest}")
            module_uuids = []
            for m in modules:
                if not isinstance(m, dict) or not isinstance(m.get("uuid"), str) or not UUID.fullmatch(m["uuid"]):
                    raise ValueError(f"manifest module uuid must be a valid UUID: {manifest}")
                mv = m.get("version")
                if not isinstance(mv, list) or len(mv) != 3 or any(type(v) is not int or v < 0 for v in mv):
                    raise ValueError(f"manifest module version must be [x, y, z]: {manifest}")
                if m.get("type") not in ("data", "script", "resources", "client_data", "interface", "world_template", "skin_pack", "persona_piece"):
                    raise ValueError(f"unknown manifest module type: {manifest}")
                module_uuids.append(m["uuid"].lower())
            for m in modules:
                if m.get("type") == "script":
                    entry = m.get("entry")
                    entry_path = pathlib.PurePosixPath(entry) if isinstance(entry, str) else None
                    if (not isinstance(entry, str) or not entry or "\\" in entry
                            or entry_path.is_absolute() or ".." in entry_path.parts
                            or not entry.endswith(".js") or not (path / entry).is_file()):
                        raise ValueError(f"script module entry must name a file in the pack: {manifest}")
            types = {m.get("type") for m in modules if isinstance(m, dict) and isinstance(m.get("type"), str)}
            if types & {"data", "script"} and "resources" in types:
                raise ValueError(f"mixed behavior/resource pack is not supported: {manifest}")
            expected = {"data", "script"} if kind == "behavior_packs" else {"resources"}
            if not any(m.get("type") in expected for m in modules if isinstance(m, dict)):
                raise ValueError(f"missing {'/'.join(sorted(expected))} module: {manifest}")
            if path.name.lower() != uid.lower():
                raise ValueError(f"pack folder must be named by its UUID: {path} (manifest {uid})")
            deps = data.get("dependencies", [])
            if not isinstance(deps, list):
                raise ValueError(f"manifest dependencies must be a list: {manifest}")
            dep_uuids = []
            for d in deps:
                if not isinstance(d, dict) or ("uuid" in d) == ("module_name" in d):
                    raise ValueError(f"dependency must have exactly one of uuid / module_name: {manifest}")
                if "uuid" in d:
                    if not isinstance(d["uuid"], str) or not UUID.fullmatch(d["uuid"]):
                        raise ValueError(f"dependency uuid must be a valid UUID: {manifest}")
                    dep_uuids.append((d["uuid"].lower(), d.get("version")))
                elif not isinstance(d["module_name"], str) or not d["module_name"].strip():
                    raise ValueError(f"dependency module_name must be a non-empty string: {manifest}")
                elif not isinstance(d.get("version"), str) or not re.fullmatch(r"\d+\.\d+\.\d+(-beta)?", d["version"]):
                    raise ValueError(f"dependency module_name version must be x.y.z: {manifest}")
            found.append((kind, uid.lower(), version, path.name, dep_uuids, module_uuids))
    ids = [x[1] for x in found]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate pack UUID")
    versions = {u: v for _, u, v, _, _, _ in found}
    for kind, uid, version, name, dep_uuids, _ in found:
        for dep, dep_version in dep_uuids:
            if dep == uid:
                raise ValueError(f"pack {uid} depends on itself")
            if dep not in ids:
                raise ValueError(f"pack {uid} depends on missing pack {dep}")
            if dep_version is None or (not isinstance(dep_version, list) or len(dep_version) != 3
                    or any(type(v) is not int or v < 0 for v in dep_version)
                    or dep_version != versions[dep]):
                raise ValueError(f"pack {uid} requires {dep} version {dep_version}, found {versions[dep]}")
    graph = {u: [d for d, _ in deps] for _, u, _, _, deps, _ in found}
    order = dependency_order(graph, {u: k for k, u, *_ in found})
    all_module_uuids = [m for *_, mods in found for m in mods]
    if len(all_module_uuids) != len(set(all_module_uuids)):
        raise ValueError("duplicate module UUID")
    if set(all_module_uuids) & set(ids):
        raise ValueError("module UUID collides with pack UUID")
    by_uid = {u: (k, u, v, n) for k, u, v, n, _, _ in found}
    return [by_uid[uid] for uid in order]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pack_root", type=pathlib.Path, help="staged root containing behavior_packs and resource_packs")
    parser.add_argument("--world", type=pathlib.Path, help="write activation JSON only to an OFFLINE test world")
    args = parser.parse_args()
    if args.pack_root.is_symlink():
        raise ValueError("pack root must not be a symbolic link")
    packs = inspect(args.pack_root)
    if not packs:
        raise ValueError("no packs found")
    for kind, uid, version, name in packs:
        print(f"{kind}/{name}: {uid} {version}")
    if args.world:
        if (args.world.is_symlink() or not args.world.is_dir()
                or any(parent.is_symlink() for parent in args.world.absolute().parents)):
            raise ValueError("test world must be an existing non-symlink directory")
        # Check both targets before writing either, so a refusal cannot
        # leave a half-written activation behind.
        plan = []
        for kind, filename in (("behavior_packs", "world_behavior_packs.json"), ("resource_packs", "world_resource_packs.json")):
            target = args.world / filename
            if target.exists() or target.is_symlink():
                raise ValueError(f"refusing to overwrite existing activation: {target}")
            payload = [{"pack_id": uid, "version": version} for k, uid, version, _ in packs if k == kind]
            plan.append((target, payload))
        written = []
        try:
            for target, payload in plan:
                # Exclusive create protects files added between preflight and write.
                with target.open("x", encoding="utf-8") as stream:
                    written.append(target)
                    stream.write(json.dumps(payload, indent=2) + "\n")
                print(f"created {target}")
        except BaseException:
            for target in written:
                target.unlink()
            raise

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, json.JSONDecodeError, RecursionError) as exc:
        print(f"addon validation failed: {exc}", file=sys.stderr)
        sys.exit(1)
