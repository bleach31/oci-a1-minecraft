#!/usr/bin/env python3
"""Optional OCI ARM64 regression; no BDS, account, network or state mount."""
import json
from pathlib import Path
import platform
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OLD_TMPFS = "/tmp:rw,nosuid,nodev,size=256m,mode=1777"
NEW_TMPFS = [
    "/tmp:rw,nosuid,nodev,noexec,size=256m,mode=1777",
    "/run/mcxboxbroadcast-native:rw,exec,nosuid,nodev,size=64m,mode=0700,uid=1001,gid=1001",
]
JAVA_OPTIONS = "-Dorg.sqlite.tmpdir=/run/mcxboxbroadcast-native"
INNER = r'''
set -Eeuo pipefail
awk '$2=="/tmp" || $2=="/run/mcxboxbroadcast-native" { print "MOUNT " $2 " " $4 }' /proc/mounts
if test -d /run/mcxboxbroadcast-native; then
  stat -c 'NATIVE_DIR %a %u:%g' /run/mcxboxbroadcast-native
fi
cat > /tmp/SQLiteProbe.java <<'JAVA'
import java.nio.file.*;
import java.sql.*;
import com.rtm516.mcxboxbroadcast.core.storage.FileStorageManager;
class SQLiteProbe {
 public static void main(String[] args) throws Exception {
  Path history=Path.of("/tmp/probe-cache/player_history.db");
  new FileStorageManager("/tmp/probe-cache", "/tmp/no-screenshot.jpg");
  if(!Files.isRegularFile(history)) throw new IllegalStateException("history database missing");
  try(Connection connection=DriverManager.getConnection("jdbc:sqlite:"+history);
      Statement statement=connection.createStatement();
      ResultSet result=statement.executeQuery("SELECT count(*) FROM sqlite_master")) {
   if(!result.next() || result.getInt(1)<1) throw new IllegalStateException("empty database schema");
  }
  System.out.println("SQLITE_HISTORY_PASS");
  try (var lines=Files.lines(Path.of("/proc/self/maps"))) {
   if(!lines.filter(x -> x.contains("libsqlitejdbc.so"))
       .anyMatch(x -> x.contains("/run/mcxboxbroadcast-native/")))
    throw new IllegalStateException("library not mapped from dedicated directory");
  }
  System.out.println("DEDICATED_NATIVE_MAPPING_PASS");
 }
}
JAVA
if java --class-path /opt/app/MCXboxBroadcastStandalone.jar /tmp/SQLiteProbe.java >/tmp/probe.log 2>&1; then
  grep -E '^(SQLITE_HISTORY_PASS|DEDICATED_NATIVE_MAPPING_PASS)$' /tmp/probe.log
else
  grep -E -m 3 'UnsatisfiedLinkError|failed to map segment|player history|error:|Exception in thread' /tmp/probe.log || true
  exit 1
fi
'''


def run(image, tmpfs, env=None):
    # Do not mount the real /opt/app/config or any host file/socket.
    cmd = ["docker", "--host", "unix:///var/run/docker.sock", "run", "--rm", "--pull", "never",
           "--platform", "linux/arm64", "--network", "none", "--read-only",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
           "--workdir", "/tmp", "-i", "--entrypoint", "timeout"]
    for value in tmpfs:
        cmd.extend(["--tmpfs", value])
    if env is not None:
        cmd.extend(["--env", "JAVA_TOOL_OPTIONS=" + env])
    # The in-container timeout bounds the probe even if its CLI is interrupted.
    return subprocess.run(cmd + [image, "--kill-after=5s", "35s", "bash", "-s"],
                          input=INNER.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=55, check=False)


def mount(output, path):
    lines = [line.split(" ", 2)[2].split(",") for line in output.splitlines()
             if line.startswith(f"MOUNT {path} ")]
    if len(lines) != 1:
        raise RuntimeError(f"missing mount evidence for {path}")
    return set(lines[0])


def main():
    if platform.machine() not in ("aarch64", "arm64"):
        raise RuntimeError("this native-image regression must run on ARM64")
    service = json.loads((ROOT / "deploy/mcxboxbroadcast/compose.yaml").read_text())["services"]["broadcaster"]
    if service["tmpfs"] != NEW_TMPFS or service["environment"] != {"JAVA_TOOL_OPTIONS": JAVA_OPTIONS}:
        raise RuntimeError("update the regression when the native extraction policy changes")
    old = run(service["image"], [OLD_TMPFS])
    old_out = old.stdout.decode()
    print(f"OLD exit={old.returncode}\n{old_out}", flush=True)
    if (old.returncode == 0 or "noexec" not in mount(old_out, "/tmp")
            or "failed to map segment" not in old_out):
        raise RuntimeError("old configuration did not reproduce the expected native loader failure")
    new = run(service["image"], service["tmpfs"], service["environment"]["JAVA_TOOL_OPTIONS"])
    new_out = new.stdout.decode()
    print(f"NEW exit={new.returncode}\n{new_out}", flush=True)
    dedicated = mount(new_out, "/run/mcxboxbroadcast-native")
    if (new.returncode != 0 or "noexec" not in mount(new_out, "/tmp")
            or not {"nosuid", "nodev"} <= dedicated or "noexec" in dedicated
            or "NATIVE_DIR 700 1001:1001" not in new_out
            or "SQLITE_HISTORY_PASS" not in new_out or "DEDICATED_NATIVE_MAPPING_PASS" not in new_out):
        raise RuntimeError("dedicated native-library regression failed")
    print("OLD_REJECT_NEW_PASS")


if __name__ == "__main__":
    main()
