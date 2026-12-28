#!/usr/bin/env python3
"""Guarded control of the optional MCXboxBroadcast service, never the BDS."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy" / "mcxboxbroadcast"
SERVER = Path("/opt/minecraft/server")
STATE = Path("/var/lib/mcxboxbroadcast")
COMPOSE = ["docker", "--host", "unix:///var/run/docker.sock", "compose", "-p",
           "mcxboxbroadcast", "-f", str(DEPLOY / "compose.yaml")]


def reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON field")
        obj[key] = value
    return obj


def check_access(server):
    """Require the on-disk private BDS configuration; do not print identities."""
    expected = {
        "online-mode": "true",
        "allow-list": "true",
        "server-port": "19132",
        "transport": "nethernet",
    }
    lines = (server / "server.properties").read_text(encoding="utf-8-sig").splitlines()
    for key, value in expected.items():
        found = [line for line in lines if line.partition("=")[0].strip() == key]
        if found != [f"{key}={value}"]:
            raise ValueError(f"require exactly one {key}={value} setting")
    entries = json.loads((server / "allowlist.json").read_text(encoding="utf-8-sig"),
                         object_pairs_hook=reject_duplicate_keys)
    if not isinstance(entries, list) or not entries:
        raise ValueError("allowlist must contain approved players")
    names = set()
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        if (not isinstance(name, str) or not name.strip() or name != name.strip()
                or any(ord(c) < 32 for c in name)):
            raise ValueError("invalid allowlist player entry")
        key = name.casefold()
        if key in names:
            raise ValueError("duplicate allowlist player entry")
        names.add(key)
    return len(entries)


def check_state(state, template, *, require_cache):
    """The pinned upstream app writes only to its dedicated, private state."""
    info = state.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid == 0 or info.st_gid == 0):
        raise ValueError("state must be a non-root-owned directory with mode 0700")
    config = state / "config.yml"
    cfg_info = config.lstat()
    if (not stat.S_ISREG(cfg_info.st_mode) or stat.S_IMODE(cfg_info.st_mode) != 0o600
            or (cfg_info.st_uid, cfg_info.st_gid) != (info.st_uid, info.st_gid)):
        raise ValueError("config.yml must be a private regular file owned by the state owner")
    if config.read_bytes() != template.read_bytes():
        raise ValueError("config.yml does not match the pinned safe template")
    # Independently refuse an accidentally altered template even if copied to state.
    try:
        data = json.loads(config.read_bytes(), object_pairs_hook=reject_duplicate_keys)
        require = (
            data["config-version"] == 9
            and data["session"]["remote-address"] == "host.docker.internal"
            and data["session"]["remote-port"] == "19132"
            and data["session"]["query-server"] is True
            and data["session"]["config-fallback"] is False
            and data["friend-sync"]["auto-friend"] is False
            and data["friend-sync"]["initial-invite"] is False
            and data["friend-sync"]["expiry"]["enabled"] is False
            and data["notifications"]["enabled"] is False
            and data["debug-mode"] is False
        )
    except (KeyError, TypeError):
        require = False
    if not require:
        raise ValueError("required private broadcaster configuration is not present")
    cache = state / "cache"
    if cache.is_symlink():
        raise ValueError("cache must not be a symbolic link")
    if cache.exists() and not cache.is_dir():
        raise ValueError("cache must be a directory")
    if require_cache:
        token_cache = cache / "cache.json"
        token_info = token_cache.lstat()
        if not stat.S_ISREG(token_info.st_mode) or token_info.st_size == 0:
            raise ValueError("login cache is missing or invalid; use login first")


def check_live():
    subprocess.run(["systemctl", "is-active", "--quiet", "minecraft.service"], check=True)
    # This is a read-only capability query to the existing local BDS.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:19132/v1/join", timeout=5) as response:
        if response.status != 200:
            raise ValueError("BDS NetherNet capability query failed")


def control(action, confirmed_private_access=False):
    if action in ("login", "start") and not confirmed_private_access:
        raise ValueError("first confirm existing players can join and an unapproved player cannot")
    if action in ("check", "login", "start"):
        count = check_access(SERVER)
        check_state(STATE, DEPLOY / "config.example.yml", require_cache=action == "start")
        check_live()
        subprocess.run(COMPOSE + ["config", "--quiet"], check=True)
        print(f"Private BDS preflight passed ({count} approved entries; no names printed).", flush=True)
    if action == "login":
        # The same service/container as start; no one-off second session.
        subprocess.run(COMPOSE + ["up"], check=True)
    elif action == "start":
        subprocess.run(COMPOSE + ["up", "-d"], check=True)
    elif action == "stop":
        # Stopping must not depend on the state or BDS checks.
        subprocess.run(COMPOSE + ["stop", "broadcaster"], check=True)
    elif action == "status":
        subprocess.run(COMPOSE + ["ps", "-a"], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "login", "start", "stop", "status"))
    parser.add_argument("--confirmed-private-access", action="store_true",
                        help="administrator has verified approved joins and unapproved denial")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run with sudo (BDS settings and Docker access)")
    try:
        control(args.action, args.confirmed_private_access)
    except (OSError, ValueError, subprocess.CalledProcessError, urllib.error.URLError) as exc:
        # Never display allowlist contents, tokens, or raw capabilities.
        if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
            print("Broadcaster control failed: malformed configuration", file=sys.stderr)
        elif isinstance(exc, OSError):
            print(f"Broadcaster control failed: {type(exc).__name__}; check private paths and connectivity",
                  file=sys.stderr)
        else:
            print(f"Broadcaster control failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
