#!/usr/bin/env python3
"""Guarded control of the optional MCXboxBroadcast service, never the BDS."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
import signal
from pathlib import Path
import stat
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy" / "mcxboxbroadcast"
SERVER = Path("/opt/minecraft/server")
STATE = Path("/var/lib/mcxboxbroadcast")
# Measured from the pinned Build 167 ARM64 JAR (26.70).
PINNED_PROTOCOL = 2259
COMPOSE = ["docker", "--host", "unix:///var/run/docker.sock", "compose", "-p",
           "mcxboxbroadcast", "-f", str(DEPLOY / "compose.yaml")]


def reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON field")
        obj[key] = value
    return obj


def require_properties(data, *, private):
    expected = {
        "online-mode": "true",
        "allow-list": "true" if private else "false",
        "server-port": "19132",
        "transport": "nethernet",
    }
    lines = data.decode("utf-8-sig").splitlines()
    for key, value in expected.items():
        found = [line for line in lines if line.partition("=")[0].strip() == key]
        if found != [f"{key}={value}"]:
            raise ValueError(f"require exactly one {key}={value} setting")

def validate_names(tags):
    if not tags:
        raise ValueError("allowlist must contain approved players")
    names = set()
    for name in tags:
        if (not isinstance(name, str) or not name.strip() or name != name.strip()
                or any(ord(c) < 32 for c in name)):
            raise ValueError("invalid allowlist player entry")
        key = name.casefold()
        if key in names:
            raise ValueError("duplicate allowlist player entry")
        names.add(key)
    return len(tags)


def check_access(server):
    """Require the on-disk private BDS configuration; do not print identities."""
    require_properties((server / "server.properties").read_bytes(), private=True)
    entries = json.loads((server / "allowlist.json").read_text(encoding="utf-8-sig"),
                         object_pairs_hook=reject_duplicate_keys)
    if not isinstance(entries, list):
        raise ValueError("allowlist must contain approved players")
    return validate_names([entry.get("name") if isinstance(entry, dict) else None
                           for entry in entries])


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


def capability(body):
    """Validate the documented GET /v1/join metadata without printing it."""
    if len(body) > 65536:
        raise ValueError("BDS capability response too large")
    data = json.loads(body, object_pairs_hook=reject_duplicate_keys)
    if (not isinstance(data, dict)
            or any(not isinstance(data.get(key), str) for key in ("name", "version", "level"))
            or not data["version"]
            or any(type(data.get(key)) is not int
                   for key in ("protocol", "players", "maxPlayers", "gameType"))
            or data["protocol"] <= 0 or data["players"] < 0 or data["maxPlayers"] <= 0
            or data["gameType"] not in (0, 1, 2)):
        raise ValueError("invalid BDS NetherNet capability metadata")
    return data


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_local_capability():
    # Read-only capability query to the existing local BDS.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open("http://127.0.0.1:19132/v1/join", timeout=5) as response:
        if response.status != 200:
            raise ValueError("BDS NetherNet capability query failed")
        return capability(response.read(65537))


def check_live():
    subprocess.run(["systemctl", "is-active", "--quiet", "minecraft.service"], check=True)
    data = read_local_capability()
    if data["protocol"] != PINNED_PROTOCOL:
        raise ValueError("BDS protocol does not match the pinned broadcaster build")
    return data["protocol"], data["version"]


def check_bridge(expected):
    # Same Compose network/host-gateway mapping, but no state/credentials mount.
    result = subprocess.run(COMPOSE + ["run", "--rm", "--no-deps", "-T", "probe"],
                            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=30)
    body, _, code = result.stdout.rpartition(b"\n")
    if code.strip() != b"200":
        raise ValueError("bridge BDS capability query failed")
    data = capability(body)
    if (data["protocol"], data["version"]) != expected:
        raise ValueError("bridge BDS capability does not match the local server")


def broadcaster_running():
    result = subprocess.run(COMPOSE + ["ps", "-q", "--status", "running", "--status", "paused",
                                       "--status", "restarting", "broadcaster"], check=True, stdout=subprocess.PIPE)
    return bool(result.stdout.strip())


def foreground_login():
    # The caller has already rejected an existing service and holds the
    # operation lock. If Popen itself fails, do not stop anything.
    argv = COMPOSE + ["up", "broadcaster"]
    process = subprocess.Popen(argv)
    interrupted = False
    try:
        code = process.wait()
        if code:
            raise subprocess.CalledProcessError(code, argv)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        # Ctrl+C may interrupt the Compose CLI before its container is stopped.
        # End the CLI first, then explicitly stop ONLY our service, and recheck.
        # Repeated Ctrl+C during this short cleanup must not leave it running.
        previous = {sig: signal.signal(sig, signal.SIG_IGN)
                    for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            finally:
                try:
                    subprocess.run(COMPOSE + ["stop", "broadcaster"], check=True)
                finally:
                    if broadcaster_running():
                        raise ValueError("foreground login ended but broadcaster is still running; stop it explicitly")
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    if interrupted:
        print("Foreground login interrupted; broadcaster stop verified.", flush=True)


def control(action, confirmed_private_access=False, confirmed_private_pilot=False):
    if confirmed_private_access and confirmed_private_pilot:
        raise ValueError("choose full confirmation or limited owner pilot")
    if action in ("login", "start") and not (confirmed_private_access or confirmed_private_pilot):
        raise ValueError("first confirm existing players can join and an unapproved player cannot")
    if action == "login" and broadcaster_running():
        raise ValueError("broadcaster is already running; stop it before foreground login")
    if action in ("check", "login", "start"):
        count = check_access(SERVER)
        check_state(STATE, DEPLOY / "config.example.yml", require_cache=action == "start")
        local = check_live()
        subprocess.run(COMPOSE + ["config", "--quiet"], check=True)
        check_bridge(local)
        print(f"Private BDS preflight passed ({count} approved entries; no names printed).", flush=True)
        if confirmed_private_pilot and action in ("login", "start"):
            print("Owner-only pilot: other approved joins and unauthorized denial not yet verified; do not add friends.", flush=True)
    if action == "login":
        # The same service/container as start; no one-off second session.
        foreground_login()
    elif action == "start":
        subprocess.run(COMPOSE + ["up", "-d", "broadcaster"], check=True)
    elif action == "stop":
        # Stopping must not depend on the state or BDS checks.
        subprocess.run(COMPOSE + ["stop", "broadcaster"], check=True)
    elif action == "status":
        subprocess.run(COMPOSE + ["ps", "-a"], check=True)


@contextmanager
def control_lock():
    # Coordinate broadcaster control and the opt-in initial BDS access change.
    fd = os.open("/run/mcxboxbroadcast-control.lock",
                 os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "rb"):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another control operation is active; finish it first") from None
        yield


def controlled_action(action, confirmed, pilot=False):
    if action in ("check", "status"):
        return control(action, confirmed, pilot)
    with control_lock():
        return control(action, confirmed, pilot)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "login", "start", "stop", "status"))
    confirmation = parser.add_mutually_exclusive_group()
    confirmation.add_argument("--confirmed-private-access", action="store_true",
                              help="administrator verified all approved joins and unapproved denial")
    confirmation.add_argument("--confirmed-private-pilot", action="store_true",
                              help="owner verified own direct join and dedicated Xbox friends are owner only; other checks pending")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run with sudo (BDS settings and Docker access)")
    def interrupted(*_):
        raise KeyboardInterrupt

    if args.action == "login":
        signal.signal(signal.SIGTERM, interrupted)
    try:
        controlled_action(args.action, args.confirmed_private_access, args.confirmed_private_pilot)
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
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
