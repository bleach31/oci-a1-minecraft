#!/usr/bin/env python3
"""Initial switch from an empty, disabled BDS allowlist to approved players only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile

import mcxboxbroadcast as hub

NAMES = ("allowlist.json", "server.properties")


def snapshot(server):
    result = {}
    for name in NAMES:
        path = server / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("BDS access files must be regular files")
        result[name] = (path.read_bytes(), info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode))
    return result


def candidates(old, raw_tags):
    hub.require_properties(old["server.properties"][0], private=False)
    existing = json.loads(old["allowlist.json"][0].decode("utf-8-sig"),
                          object_pairs_hook=hub.reject_duplicate_keys)
    if existing != []:
        raise ValueError("initial transition requires an empty existing allowlist; do not overwrite it")
    tags = [line.removesuffix("\r") for line in raw_tags.decode("utf-8-sig").split("\n")]
    tags = [tag for tag in tags if tag]
    hub.validate_names(tags)
    props, count = re.subn(rb"(?m)^(\xef\xbb\xbf)?allow-list=false(?=\r?$)",
                           lambda m: (m.group(1) or b"") + b"allow-list=true",
                           old["server.properties"][0])
    if count != 1:
        raise ValueError("cannot change exactly one allow-list line")
    hub.require_properties(props, private=True)
    allow = json.dumps([{"name": tag, "ignoresPlayerLimit": False} for tag in tags],
                       ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    return {"allowlist.json": (allow, *old["allowlist.json"][1:]),
            "server.properties": (props, *old["server.properties"][1:])}


def atomic_write(path, record):
    data, uid, gid, mode = record
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            info = os.fstat(handle.fileno())
            if (info.st_uid, info.st_gid) != (uid, gid):
                os.fchown(handle.fileno(), uid, gid)
            os.fchmod(handle.fileno(), mode)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def hashes(files):
    return {name: hashlib.sha256(record[0]).hexdigest() for name, record in files.items()}


def backup_access(server, old, desired):
    backup = Path(tempfile.mkdtemp(prefix="allowlist-before.", dir=server.parent))
    for name in NAMES:
        atomic_write(backup / name, old[name])
    if snapshot(backup) != old:
        raise ValueError("backup readback disagrees with the stopped server")
    # Only a directory with this completed manifest is a restoration source.
    receipt = json.dumps({"before": hashes(old), "after": hashes(desired)}, indent=2).encode() + b"\n"
    atomic_write(backup / "manifest.json", (receipt, os.geteuid(), os.getegid(), 0o600))
    return backup


def service_state(unit):
    return subprocess.run(["systemctl", "show", "-p", "ActiveState", "--value", unit],
                          check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def require_service(state):
    if service_state("minecraft.service") != state:
        raise ValueError(f"Minecraft service must be {state}")


def require_maintenance():
    if service_state("minecraft-update.service") not in ("inactive", "failed"):
        raise ValueError("BDS update is running; choose another maintenance window")
    active = subprocess.run(hub.COMPOSE + ["ps", "-q", "--status", "running,paused,restarting",
                                           "broadcaster"], check=True, stdout=subprocess.PIPE)
    if active.stdout.strip():
        raise ValueError("stop the broadcaster before changing BDS access")


def service_action(action):
    subprocess.run(["systemctl", action, "minecraft.service"], check=True)


def enable_initial(server, tag_path):
    old = snapshot(server)
    tags = tag_path.read_bytes()
    desired = candidates(old, tags)
    require_service("active")
    require_maintenance()
    backup = None
    changed = False
    try:
        service_action("stop")
        require_service("inactive")
        require_maintenance()
        # Recheck exactly the same full gate after stopping; no writes yet.
        stopped = snapshot(server)
        stopped_tags = tag_path.read_bytes()
        if (hashes(stopped) != hashes(old) or stopped != old or stopped_tags != tags
                or candidates(stopped, stopped_tags) != desired):
            raise ValueError("access files or approved tags changed during preparation")
        backup = backup_access(server, stopped, desired)
        print(f"Complete backup: {backup}", flush=True)
        # Install the validated nonempty list before turning the switch on.
        changed = True
        for name in NAMES:
            atomic_write(server / name, desired[name])
        if snapshot(server) != desired:
            raise ValueError("access-file readback mismatch")
        hub.check_access(server)
        service_action("start")
        require_service("active")
    except BaseException:
        # A failure before a complete backup/first replacement must never restore
        # partial backup files. If replacement occurred, restore BOTH originals.
        if changed:
            try:
                require_maintenance()
                service_action("stop")
                require_service("inactive")
                saved = snapshot(backup)
                if saved != old:
                    raise ValueError("backup mismatch")
                for name in NAMES:
                    atomic_write(server / name, saved[name])
                if snapshot(server) != old:
                    raise ValueError("restore readback mismatch")
            except BaseException as exc:
                raise RuntimeError(f"restore failed; keep BDS stopped and inspect {backup}") from exc
        try:
            require_maintenance()
            service_action("start")
            require_service("active")
        except BaseException as exc:
            raise RuntimeError("original BDS could not be restarted; inspect service and backup") from exc
        raise
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tags", type=Path, required=True, help="private file, one approved tag per line")
    parser.add_argument("--apply", action="store_true", help="stop, back up and apply the access-only change")
    parser.add_argument("--confirmed-idle", action="store_true",
                        help="administrator verified every existing player and scheduled an empty maintenance window")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run with sudo")
    if args.apply and not args.confirmed_idle:
        parser.error("apply requires --confirmed-idle")
    try:
        if not args.apply:
            desired = candidates(snapshot(hub.SERVER), args.tags.read_bytes())
            print(f"Initial private-access plan valid: {len(json.loads(desired['allowlist.json'][0]))} entries.")
        else:
            # Cooperatively serialize with the broadcaster CLI.
            with hub.control_lock():
                enable_initial(hub.SERVER, args.tags)
            print("Private access applied; verify authorized joins and unauthorized denial before login.")
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError, KeyboardInterrupt) as exc:
        if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
            print("Private access failed: malformed input", file=sys.stderr)
        elif isinstance(exc, OSError):
            print(f"Private access failed: {type(exc).__name__}; check files/service", file=sys.stderr)
        else:
            print(f"Private access failed: {exc}", file=sys.stderr)
        return 1
    return 0


def interrupted(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    # A normal interrupt enters rollback. A hard kill/power loss requires
    # the retained backup and explicit operator recovery.
    signal.signal(signal.SIGTERM, interrupted)
    sys.exit(main())
