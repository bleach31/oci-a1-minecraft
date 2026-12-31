#!/usr/bin/env python3
"""Safely unpack locally obtained .mcaddon/.mcpack files into a NEW staging directory.

No network access, host configuration changes, or live-world writes.
"""
import argparse
import hashlib
import importlib.util
import io
import json
import pathlib
import re
import shutil
import sys
import zipfile

UUID = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_UNPACKED = 128 * 1024 * 1024
MAX_FILES = 4000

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

def read_bounded(z, entry, limit):
    chunks, total = [], 0
    with z.open(entry) as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("unpacked size exceeds limit")
            chunks.append(chunk)
    return b"".join(chunks)

def safe_members(z):
    entries = z.infolist()
    if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_UNPACKED:
        raise ValueError("archive limits exceeded")
    for e in entries:
        p = pathlib.PurePosixPath(e.filename)
        if not e.filename or p.is_absolute() or ".." in p.parts or "\\" in e.filename:
            raise ValueError(f"unsafe path: {e.filename!r}")
        if ((e.external_attr >> 16) & 0o170000) == 0o120000:
            raise ValueError(f"symlink rejected: {e.filename}")
    return entries

def extract_pack(data, budget=None):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = safe_members(z)
        if budget is not None:
            budget[0] -= sum(e.file_size for e in entries)
            if budget[0] < 0:
                raise ValueError("combined unpacked size exceeds limit")
        manifests = [e for e in entries if pathlib.PurePosixPath(e.filename).name == "manifest.json"]
        if len(manifests) != 1:
            raise ValueError("expected one manifest.json per pack")
        manifest_path = pathlib.PurePosixPath(manifests[0].filename)
        prefix = manifest_path.parent
        obj = strict_loads(read_bounded(z, manifests[0], 16 * 1024 * 1024).decode("utf-8-sig"))
        if not isinstance(obj, dict):
            raise ValueError("manifest must be a JSON object")
        header = obj.get("header", {})
        if not isinstance(header, dict):
            raise ValueError("manifest header must be an object")
        uid, version = header.get("uuid"), header.get("version")
        if not isinstance(uid, str) or not UUID.fullmatch(uid):
            raise ValueError("invalid pack UUID")
        if not isinstance(version, list) or len(version) != 3 or any(type(v) is not int or v < 0 for v in version):
            raise ValueError("invalid pack version")
        if obj.get("format_version") not in (1, 2) or type(obj.get("format_version")) is not int:
            raise ValueError("manifest format_version must be an integer")
        if not isinstance(header.get("name"), str) or not header["name"].strip():
            raise ValueError("manifest header.name is required")
        mev = header.get("min_engine_version")
        if not isinstance(mev, list) or len(mev) != 3 or any(type(v) is not int or v < 0 for v in mev):
            raise ValueError("manifest min_engine_version must be [x, y, z]")
        modules = obj.get("modules", [])
        if not isinstance(modules, list) or not modules:
            raise ValueError("manifest modules must be a non-empty list")
        module_uuids = []
        for m in modules:
            if not isinstance(m, dict) or not isinstance(m.get("uuid"), str) or not UUID.fullmatch(m["uuid"]):
                raise ValueError("manifest module uuid must be a valid UUID")
            mv = m.get("version")
            if not isinstance(mv, list) or len(mv) != 3 or any(type(v) is not int or v < 0 for v in mv):
                raise ValueError("manifest module version must be [x, y, z]")
            if m.get("type") not in ("data", "script", "resources", "client_data", "interface", "world_template", "skin_pack", "persona_piece"):
                raise ValueError(f"unknown manifest module type: {m.get('type')!r}")
            module_uuids.append(m["uuid"].lower())
        types = {m.get("type") for m in modules if isinstance(m, dict) and isinstance(m.get("type"), str)}
        if types & {"data", "script"} and "resources" in types:
            raise ValueError("mixed behavior/resource pack is not supported")
        if types & {"data", "script"}:
            kind = "behavior_packs"
        elif "resources" in types:
            kind = "resource_packs"
        else:
            raise ValueError("unsupported pack module type")
        deps = obj.get("dependencies", [])
        if not isinstance(deps, list):
            raise ValueError("manifest dependencies must be a list")
        dep_uuids = []
        for d in deps:
            if not isinstance(d, dict) or ("uuid" in d) == ("module_name" in d):
                raise ValueError("dependency must have exactly one of uuid / module_name")
            if "uuid" in d:
                if not isinstance(d["uuid"], str) or not UUID.fullmatch(d["uuid"]):
                    raise ValueError("dependency uuid must be a valid UUID")
                dep_uuids.append((d["uuid"].lower(), d.get("version")))
            elif not isinstance(d["module_name"], str) or not d["module_name"].strip():
                raise ValueError("dependency module_name must be a non-empty string")
            elif not isinstance(d.get("version"), str) or not re.fullmatch(r"\d+\.\d+\.\d+(-beta)?", d["version"]):
                raise ValueError("dependency module_name version must be x.y.z")
        files = {}
        dirs = []
        for e in entries:
            if e.is_dir():
                dpath = pathlib.PurePosixPath(e.filename)
                if prefix != pathlib.PurePosixPath("."):
                    try:
                        dpath = dpath.relative_to(prefix)
                    except ValueError:
                        raise ValueError("directory outside pack root")
                if dpath.as_posix() != ".":
                    dirs.append(dpath.as_posix())
                continue
            path = pathlib.PurePosixPath(e.filename)
            if prefix != pathlib.PurePosixPath("."):
                try:
                    path = path.relative_to(prefix)
                except ValueError:
                    raise ValueError("file outside pack root")
            if path.as_posix() == ".":
                raise ValueError("invalid pack path")
            if path.as_posix() in files:
                raise ValueError("duplicate filename")
            if path.as_posix().casefold() in {name.casefold() for name in files}:
                raise ValueError("duplicate filename (case-insensitive)")
            files[path.as_posix()] = read_bounded(z, e, e.file_size)
        seen_components = {}
        for name in list(files) + dirs:
            parts = name.split("/")
            for i in range(1, len(parts) + 1):
                prefix = "/".join(parts[:i])
                folded = prefix.casefold()
                if folded in seen_components and seen_components[folded] != prefix:
                    raise ValueError(f"case-insensitive path conflict: {name}")
                seen_components[folded] = prefix
        for m in modules:
            if m.get("type") == "script":
                entry = m.get("entry")
                entry_path = pathlib.PurePosixPath(entry) if isinstance(entry, str) else None
                if (not isinstance(entry, str) or not entry or "\\" in entry
                        or entry_path.is_absolute() or ".." in entry_path.parts
                        or not entry_path.as_posix().endswith(".js") or entry_path.as_posix() not in files):
                    raise ValueError("script module entry must name a file in the pack")
        folded_files = {name.casefold() for name in files}
        for name in list(files) + dirs:
            parts = name.casefold().split("/")
            for i in range(1, len(parts)):
                if "/".join(parts[:i]) in folded_files:
                    raise ValueError(f"file/directory path conflict: {name}")
        for name in dirs:
            if name.casefold() in folded_files:
                raise ValueError(f"file/directory path conflict: {name}")
        return kind, uid.lower(), version, files, dep_uuids, dirs, module_uuids

def read_packs(archive, budget=None):
    if archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError("archive too large")
    with zipfile.ZipFile(archive) as z:
        entries = safe_members(z)
        nested = [e for e in entries if e.filename.lower().endswith(".mcpack")]
        if nested:
            # Each nested pack can expand to MAX_UNPACKED; bound the total
            # before reading any of them into memory. Compressed nested size
            # is a lower bound only, so also cap count and rely on the
            # per-pack header sum check inside extract_pack via a budget.
            if len(nested) > 64:
                raise ValueError("too many nested packs")
            for e in entries:
                if not e.is_dir() and not e.filename.lower().endswith(".mcpack"):
                    print(f"warning: ignoring non-pack entry in archive: {e.filename}", file=sys.stderr)
            if any(e.filename.endswith("manifest.json") for e in entries):
                raise ValueError("mixed nested and direct pack")
            return [extract_pack(read_bounded(z, e, MAX_ARCHIVE), budget) for e in nested]
        # Folder-style .mcaddon: BP/RP as top-level folders, each with its
        # own manifest.json (e.g. simmerfield_BP/manifest.json).
        manifests = [e for e in entries
                     if len(pathlib.PurePosixPath(e.filename).parts) == 2
                     and pathlib.PurePosixPath(e.filename).name == "manifest.json"]
        if len(manifests) > 1:
            roots = [pathlib.PurePosixPath(e.filename).parts[0] for e in manifests]
            if len(set(roots)) != len(roots):
                raise ValueError("duplicate pack folder")
            packs = []
            for root in roots:
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as sub:
                    for e in entries:
                        parts = pathlib.PurePosixPath(e.filename).parts
                        if parts and parts[0] == root:
                            rel = "/".join(parts[1:])
                            if rel:
                                sub.writestr(rel + ("/" if e.is_dir() else ""),
                                             b"" if e.is_dir() else read_bounded(z, e, e.file_size))
                packs.append(extract_pack(buf.getvalue(), budget))
            stray = [e.filename for e in entries
                     if pathlib.PurePosixPath(e.filename).parts
                     and pathlib.PurePosixPath(e.filename).parts[0] not in roots]
            if stray:
                raise ValueError(f"entries outside pack folders: {stray[:3]}")
            return packs
    return [extract_pack(archive.read_bytes(), budget)]

def sha256_of(path):
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def stage(archives, target, hashes, lock=None):
    if target.is_symlink() or any(parent.is_symlink() for parent in target.absolute().parents):
        raise ValueError("staging target must not be or be under a symbolic link")
    if target.exists():
        raise ValueError("staging target already exists")
    if len(archives) != len(hashes):
        raise ValueError("one SHA-256 required for each archive")
    packs = []
    budget = [MAX_UNPACKED]
    for archive, expected in zip(archives, hashes):
        if not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
            raise ValueError("invalid SHA-256")
        if archive.stat().st_size > MAX_ARCHIVE:
            raise ValueError("archive too large")
        if sha256_of(archive) != expected.lower():
            raise ValueError(f"SHA-256 mismatch: {archive.name}")
        packs.extend(read_packs(archive, budget))
    all_module_uuids = [m for *_, mods in packs for m in mods]
    if len(all_module_uuids) != len(set(all_module_uuids)):
        raise ValueError("duplicate module UUID")
    if sum(len(c) for _, _, _, files, _, _, _ in packs for c in files.values()) > MAX_UNPACKED:
        raise ValueError("combined unpacked size exceeds limit")
    uuids = [p[1] for p in packs]
    if len(uuids) != len(set(uuids)):
        raise ValueError("duplicate pack UUID")
    if set(all_module_uuids) & set(uuids):
        raise ValueError("module UUID collides with pack UUID")
    if not any(p[0] == "behavior_packs" for p in packs):
        raise ValueError("no behavior pack found")
    versions = {uid: version for _, uid, version, _, _, _, _ in packs}
    for _, uid, _, _, dep_uuids, _, _ in packs:
        for dep, dep_version in dep_uuids:
            if dep == uid:
                raise ValueError(f"pack {uid} depends on itself")
            if dep not in uuids:
                raise ValueError(f"pack {uid} depends on missing pack {dep}")
            if dep_version is None or (not isinstance(dep_version, list) or len(dep_version) != 3
                    or any(type(v) is not int or v < 0 for v in dep_version)
                    or dep_version != versions[dep]):
                raise ValueError(f"pack {uid} requires {dep} version {dep_version}, staged {versions[dep]}")
    graph = {uid: [d for d, _ in deps] for _, uid, _, _, deps, _, _ in packs}
    # Share the same dependency policy as validation of unpacked packs.
    # Load the adjacent script by path, like prepare-addon-test.py, so CLI
    # and importlib-based callers are independent of their working directory.
    spec = importlib.util.spec_from_file_location("validate_addons", pathlib.Path(__file__).with_name("validate-addons.py"))
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    validator.dependency_order(graph, {uid: kind for kind, uid, *_ in packs})
    if lock is not None:
        check_lock(lock, packs, hashes)
    target.mkdir(parents=True)
    try:
        for kind, uid, version, files, _, dirs, _ in packs:
            dest = target / kind / uid
            dest.mkdir(parents=True)
            for name in dirs:
                (dest / name).mkdir(parents=True, exist_ok=True)
            for name, content in files.items():
                path = dest / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            print(f"{kind}/{uid} {version}")
    except BaseException:
        shutil.rmtree(target)
        raise

def check_lock(lock_path, packs, hashes):
    lock = strict_loads(lock_path.read_text(encoding="utf-8"))
    if not isinstance(lock, dict) or not isinstance(lock.get("addons", []), list) or not all(isinstance(a, dict) for a in lock.get("addons", [])):
        raise ValueError("invalid addon lock structure")
    for addon in lock.get("addons", []):
        for key in ("sha256", "behavior_pack_uuid", "resource_pack_uuid"):
            if addon.get(key) is not None and not isinstance(addon[key], str):
                raise ValueError("invalid addon lock structure")
    if lock.get("schema_version") != 1 or type(lock.get("schema_version")) is not int:
        raise ValueError("unsupported addon lock schema_version")
    if lock.get("status") not in ("pending-archive-verification", "verified"):
        raise ValueError(f"unknown addon lock status: {lock.get('status')!r}")
    if lock.get("status") != "verified":
        print("warning: addon lock is not verified; archive provenance is unconfirmed", file=sys.stderr)
        return
    all_hashes = [a["sha256"].lower() for a in lock.get("addons", []) if a.get("sha256")]
    if len(all_hashes) != len(set(all_hashes)):
        raise ValueError("duplicate SHA-256 in verified addon lock")
    for addon in lock.get("addons", []):
        if not addon.get("behavior_pack_uuid") and not addon.get("resource_pack_uuid"):
            raise ValueError("verified addon lock entry without pack UUID")
        if not addon.get("sha256") or not re.fullmatch(r"[0-9a-fA-F]{64}", addon["sha256"]):
            raise ValueError("verified addon lock entry without valid SHA-256")
        for key, version_key in (("behavior_pack_uuid", "behavior_pack_version"),
                                 ("resource_pack_uuid", "resource_pack_version")):
            if addon.get(key):
                locked_version = addon.get(version_key) or addon.get("version")
                if not locked_version or not re.fullmatch(r"\d+\.\d+\.\d+", str(locked_version)):
                    raise ValueError("verified addon lock entry without valid pack version (x.y.z)")
    locked_hashes = set(all_hashes)
    if {h.lower() for h in hashes} != locked_hashes:
        raise ValueError("archive SHA-256 set does not exactly match the verified addon lock")
    locked = {}
    for addon in lock.get("addons", []):
        for key, version_key in (("behavior_pack_uuid", "behavior_pack_version"),
                                 ("resource_pack_uuid", "resource_pack_version")):
            if addon.get(key):
                if addon[key].lower() in locked:
                    raise ValueError("duplicate pack UUID in verified addon lock")
                kind = "behavior_packs" if key.startswith("behavior") else "resource_packs"
                locked[addon[key].lower()] = (kind, addon.get(version_key) or addon.get("version"))
    staged = {uid: (kind, version) for kind, uid, version, _, _, _, _ in packs}
    if set(staged) != set(locked):
        raise ValueError("staged packs do not exactly match the verified addon lock")
    for uid, (kind, version) in staged.items():
        locked_kind, locked_version = locked[uid]
        if kind != locked_kind:
            raise ValueError(f"pack {uid} kind {kind} != locked {locked_kind}")
        if locked_version is not None:
            expected = [int(part) for part in str(locked_version).split(".")]
            if version != expected:
                raise ValueError(f"pack {uid} version {version} != locked {locked_version}")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--archive", type=pathlib.Path, action="append", required=True)
    p.add_argument("--sha256", action="append", required=True)
    p.add_argument("--output", type=pathlib.Path, required=True)
    p.add_argument("--lock", type=pathlib.Path, help="addons.lock.json; verified locks are enforced")
    a = p.parse_args()
    stage(a.archive, a.output, a.sha256, a.lock)

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, zipfile.BadZipFile, json.JSONDecodeError, RuntimeError, NotImplementedError, RecursionError) as exc:
        print(f"staging failed: {exc}", file=sys.stderr)
        sys.exit(1)
