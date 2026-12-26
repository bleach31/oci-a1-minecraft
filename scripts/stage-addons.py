#!/usr/bin/env python3
"""Safely unpack locally obtained .mcaddon/.mcpack files into a NEW staging directory.

No network access, host configuration changes, or live-world writes.
"""
import argparse
import hashlib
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

def extract_pack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = safe_members(z)
        manifests = [e for e in entries if pathlib.PurePosixPath(e.filename).name == "manifest.json"]
        if len(manifests) != 1:
            raise ValueError("expected one manifest.json per pack")
        manifest_path = pathlib.PurePosixPath(manifests[0].filename)
        prefix = manifest_path.parent
        obj = json.loads(z.read(manifests[0]).decode("utf-8-sig"))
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
        modules = obj.get("modules", [])
        types = {m.get("type") for m in modules if isinstance(m, dict)}
        if types & {"data", "script"}:
            kind = "behavior_packs"
        elif "resources" in types:
            kind = "resource_packs"
        else:
            raise ValueError("unsupported pack module type")
        deps = obj.get("dependencies", [])
        dep_uuids = [d["uuid"].lower() for d in deps
                     if isinstance(d, dict) and isinstance(d.get("uuid"), str)]
        files = {}
        for e in entries:
            if e.is_dir():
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
            files[path.as_posix()] = z.read(e)
        return kind, uid.lower(), version, files, dep_uuids

def read_packs(archive):
    if archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError("archive too large")
    with zipfile.ZipFile(archive) as z:
        entries = safe_members(z)
        nested = [e for e in entries if e.filename.lower().endswith(".mcpack")]
        if nested:
            if any(e.filename.endswith("manifest.json") for e in entries):
                raise ValueError("mixed nested and direct pack")
            return [extract_pack(z.read(e)) for e in nested]
    return [extract_pack(archive.read_bytes())]

def sha256_of(path):
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def stage(archives, target, hashes, lock=None):
    if target.exists():
        raise ValueError("staging target already exists")
    if len(archives) != len(hashes):
        raise ValueError("one SHA-256 required for each archive")
    packs = []
    for archive, expected in zip(archives, hashes):
        if not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
            raise ValueError("invalid SHA-256")
        if archive.stat().st_size > MAX_ARCHIVE:
            raise ValueError("archive too large")
        if sha256_of(archive) != expected.lower():
            raise ValueError(f"SHA-256 mismatch: {archive.name}")
        packs.extend(read_packs(archive))
    if sum(len(c) for _, _, _, files, _ in packs for c in files.values()) > MAX_UNPACKED:
        raise ValueError("combined unpacked size exceeds limit")
    uuids = [p[1] for p in packs]
    if len(uuids) != len(set(uuids)):
        raise ValueError("duplicate pack UUID")
    if not any(p[0] == "behavior_packs" for p in packs):
        raise ValueError("no behavior pack found")
    for _, uid, _, _, dep_uuids in packs:
        for dep in dep_uuids:
            if dep not in uuids:
                raise ValueError(f"pack {uid} depends on missing pack {dep}")
    if lock is not None:
        check_lock(lock, packs, hashes)
    target.mkdir(parents=True)
    try:
        for kind, uid, version, files, _ in packs:
            dest = target / kind / uid
            dest.mkdir(parents=True)
            for name, content in files.items():
                path = dest / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            print(f"{kind}/{uid} {version}")
    except BaseException:
        shutil.rmtree(target)
        raise

def check_lock(lock_path, packs, hashes):
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if lock.get("status") != "verified":
        print("warning: addon lock is not verified; archive provenance is unconfirmed", file=sys.stderr)
        return
    locked_hashes = {a["sha256"].lower() for a in lock.get("addons", []) if a.get("sha256")}
    for expected in hashes:
        if expected.lower() not in locked_hashes:
            raise ValueError("archive SHA-256 is not in the verified addon lock")
    locked_uuids = set()
    for addon in lock.get("addons", []):
        for key in ("behavior_pack_uuid", "resource_pack_uuid"):
            if addon.get(key):
                locked_uuids.add(addon[key].lower())
    for _, uid, _, _, _ in packs:
        if uid not in locked_uuids:
            raise ValueError(f"pack UUID {uid} is not in the verified addon lock")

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
    except (ValueError, OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        print(f"staging failed: {exc}", file=sys.stderr)
        sys.exit(1)
