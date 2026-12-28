import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mcxboxbroadcast", ROOT / "scripts/mcxboxbroadcast.py")
hub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub)

PROPERTIES = "online-mode=true\nallow-list=true\nserver-port=19132\ntransport=nethernet\n"


class BroadcastTemplateTests(unittest.TestCase):
    def test_template_is_fixed_and_private(self):
        # JSON is a YAML subset; use the standard library for offline CI.
        compose = json.loads((hub.DEPLOY / "compose.yaml").read_text())
        service = compose["services"]["broadcaster"]
        self.assertEqual(list(compose["services"]), ["broadcaster", "probe"])
        probe = compose["services"]["probe"]
        self.assertEqual(probe["image"], service["image"])
        self.assertEqual(probe["extra_hosts"], service["extra_hosts"])
        self.assertEqual(probe["profiles"], ["probe"])
        self.assertEqual(probe["pull_policy"], "never")
        self.assertNotIn("volumes", probe)
        self.assertNotIn("ports", probe)
        self.assertNotIn("network_mode", probe)
        self.assertEqual(probe["entrypoint"][-1], "http://host.docker.internal:19132/v1/join")
        self.assertIn("--max-time", probe["entrypoint"])
        self.assertNotIn("--location", probe["entrypoint"])
        self.assertEqual(probe["command"], [])
        self.assertEqual(probe["logging"], {"driver": "none"})
        self.assertEqual(service["image"],
                         "ghcr.io/mcxboxbroadcast/standalone@sha256:"
                         "3ef95b8ce72e61755b5a14a137267987e2eb2a782dac06edcd550ed91e830e48")
        self.assertEqual(service["platform"], "linux/arm64")
        self.assertEqual(service["extra_hosts"], ["host.docker.internal:host-gateway"])
        self.assertNotIn("ports", service)
        self.assertNotIn("network_mode", service)
        self.assertNotIn("privileged", service)
        self.assertNotIn("user", service)  # retain upstream non-root app:app
        self.assertTrue(service["read_only"])
        self.assertEqual(service["cap_drop"], ["ALL"])
        self.assertEqual(service["security_opt"], ["no-new-privileges:true"])
        # The native SQLite JDBC loader needs executable mappings, not privileges
        # or a writable executable host mount. Keep ordinary /tmp non-executable.
        self.assertEqual(service["tmpfs"], [
            "/tmp:rw,nosuid,nodev,noexec,size=256m,mode=1777",
            "/run/mcxboxbroadcast-native:rw,exec,nosuid,nodev,size=64m,mode=0700,uid=1001,gid=1001",
        ])
        self.assertEqual(service["environment"], {
            "JAVA_TOOL_OPTIONS": "-Dorg.sqlite.tmpdir=/run/mcxboxbroadcast-native",
        })
        self.assertNotIn("tmpfs", probe)
        self.assertNotIn("environment", probe)
        self.assertEqual(service["restart"], "no")
        self.assertEqual(service["volumes"], [{
            "type": "bind", "source": "/var/lib/mcxboxbroadcast",
            "target": "/opt/app/config", "bind": {"create_host_path": False},
        }])
        config = json.loads((hub.DEPLOY / "config.example.yml").read_text())
        self.assertEqual(config["config-version"], 9)
        self.assertEqual(config["session"]["remote-address"], "host.docker.internal")
        self.assertEqual(config["session"]["remote-port"], "19132")
        self.assertIs(config["session"]["query-server"], True)
        self.assertIs(config["session"]["config-fallback"], False)
        self.assertIs(config["friend-sync"]["auto-friend"], False)
        self.assertIs(config["friend-sync"]["initial-invite"], False)
        self.assertIs(config["friend-sync"]["expiry"]["enabled"], False)
        self.assertIs(config["notifications"]["enabled"], False)
        self.assertIs(config["debug-mode"], False)


class PrivateAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = Path(self.temp.name)
        self.properties = self.server / "server.properties"
        self.allowlist = self.server / "allowlist.json"
        self.properties.write_text(PROPERTIES)
        self.allowlist.write_text(json.dumps([{"name": "Synthetic Player A"}]))

    def test_valid_private_configuration(self):
        self.assertEqual(hub.check_access(self.server), 1)

    def test_reject_disabled_missing_duplicate_or_ambiguous_setting(self):
        for value in [
            PROPERTIES.replace("allow-list=true", "allow-list=false"),
            PROPERTIES.replace("online-mode=true", "online-mode=false"),
            PROPERTIES.replace("allow-list=true\n", ""),
            PROPERTIES + "allow-list=false\n",
            PROPERTIES + " allow-list=true\n",
            PROPERTIES.replace("server-port=19132", "server-port=19142"),
            PROPERTIES.replace("transport=nethernet", "transport=raknet"),
        ]:
            with self.subTest(value=value):
                self.properties.write_text(value)
                with self.assertRaises(ValueError):
                    hub.check_access(self.server)

    def test_reject_empty_and_invalid_allowlist(self):
        for value in [
            "[]", "{}", "not json", "[{}]", '[{"name": " "}]',
            '[{"name": "A"}, {"name": "a"}]',
            '[{"name": "A", "name": "B"}]',
        ]:
            with self.subTest(value=value):
                self.allowlist.write_text(value)
                with self.assertRaises(ValueError):
                    hub.check_access(self.server)


@unittest.skipIf(os.geteuid() == 0 or os.getegid() == 0, "state fixture requires a non-root owner")
class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.template = self.root / "config.template"
        self.template.write_bytes((hub.DEPLOY / "config.example.yml").read_bytes())
        self.config = self.state / "config.yml"
        self.config.write_bytes(self.template.read_bytes())
        self.config.chmod(0o600)

    def test_private_state_login_and_cached_start(self):
        hub.check_state(self.state, self.template, require_cache=False)
        with self.assertRaises(OSError):
            hub.check_state(self.state, self.template, require_cache=True)
        cache = self.state / "cache"
        cache.mkdir()
        (cache / "cache.json").write_text("synthetic cache, not credentials")
        hub.check_state(self.state, self.template, require_cache=True)

    def test_public_or_changed_state_rejected(self):
        self.state.chmod(0o755)
        with self.assertRaises(ValueError):
            hub.check_state(self.state, self.template, require_cache=False)
        self.state.chmod(0o700)
        self.config.chmod(0o644)
        with self.assertRaises(ValueError):
            hub.check_state(self.state, self.template, require_cache=False)
        self.config.chmod(0o600)
        self.config.write_text("{}")
        with self.assertRaises(ValueError):
            hub.check_state(self.state, self.template, require_cache=False)

    def test_unsafe_template_also_rejected(self):
        data = json.loads(self.template.read_text())
        data["friend-sync"]["auto-friend"] = True
        unsafe = json.dumps(data)
        self.template.write_text(unsafe)
        self.config.write_text(unsafe)
        with self.assertRaises(ValueError):
            hub.check_state(self.state, self.template, require_cache=False)

    def test_symlink_state_or_config_is_rejected(self):
        alias = self.root / "alias"
        alias.symlink_to(self.state, target_is_directory=True)
        with self.assertRaises(ValueError):
            hub.check_state(alias, self.template, require_cache=False)
        self.config.unlink()
        self.config.symlink_to(self.template)
        with self.assertRaises(ValueError):
            hub.check_state(self.state, self.template, require_cache=False)


class ControlTests(unittest.TestCase):
    @mock.patch.object(hub, "foreground_login")
    @mock.patch.object(hub, "broadcaster_running", return_value=False)
    @mock.patch.object(hub, "check_access")
    @mock.patch.object(hub, "check_state")
    @mock.patch.object(hub, "check_live", return_value=(2259, "synthetic"))
    @mock.patch.object(hub, "check_bridge")
    @mock.patch.object(hub.subprocess, "run")
    def test_guard_and_shared_service(self, run, bridge, live, state, access, running, foreground):
        for action in ("login", "start"):
            with self.assertRaises(ValueError):
                hub.control(action)
        run.assert_not_called()
        access.assert_not_called()
        access.return_value = 2
        hub.control("login", True)
        run.assert_called_once_with(hub.COMPOSE + ["config", "--quiet"], check=True)
        foreground.assert_called_once_with()
        state.assert_called_with(hub.STATE, hub.DEPLOY / "config.example.yml", require_cache=False)
        live.assert_called_once()
        bridge.assert_called_once_with((2259, "synthetic"))
        run.reset_mock()
        hub.control("start", True)
        self.assertEqual(run.call_args_list[-1], mock.call(hub.COMPOSE + ["up", "-d", "broadcaster"], check=True))
        state.assert_called_with(hub.STATE, hub.DEPLOY / "config.example.yml", require_cache=True)

    @mock.patch.object(hub, "check_access", side_effect=ValueError("not private"))
    @mock.patch.object(hub.subprocess, "run")
    def test_failed_gate_cannot_start_and_stop_is_independent(self, run, access):
        with self.assertRaises(ValueError):
            hub.control("start", True)
        run.assert_not_called()
        hub.control("stop")
        run.assert_called_once_with(hub.COMPOSE + ["stop", "broadcaster"], check=True)

    @mock.patch.object(hub, "broadcaster_running", return_value=False)
    @mock.patch.object(hub, "check_access", return_value=1)
    @mock.patch.object(hub, "check_state", side_effect=ValueError("unsafe state"))
    @mock.patch.object(hub.subprocess, "run")
    def test_unsafe_state_cannot_login(self, run, state, access, running):
        with self.assertRaises(ValueError):
            hub.control("login", True)
        run.assert_not_called()

    @mock.patch.object(hub, "check_access", return_value=2)
    @mock.patch.object(hub, "check_state")
    @mock.patch.object(hub, "check_live", return_value=(2259, "synthetic"))
    @mock.patch.object(hub, "check_bridge")
    @mock.patch.object(hub.subprocess, "run")
    def test_owner_pilot_still_checks_all_mechanical_gates(self, run, bridge, live, state, access):
        hub.control("start", confirmed_private_pilot=True)
        bridge.assert_called_once_with((2259, "synthetic"))
        self.assertEqual(run.call_args_list[-1], mock.call(hub.COMPOSE + ["up", "-d", "broadcaster"], check=True))
        with self.assertRaises(ValueError):
            hub.control("start", True, True)

    @mock.patch.object(hub, "broadcaster_running", return_value=True)
    @mock.patch.object(hub, "check_access")
    @mock.patch.object(hub.subprocess, "run")
    def test_running_login_rejected_without_attach(self, run, access, running):
        with self.assertRaises(ValueError):
            hub.control("login", True)
        run.assert_not_called()
        access.assert_not_called()

    @mock.patch.object(hub, "check_access", return_value=2)
    @mock.patch.object(hub, "check_state")
    @mock.patch.object(hub, "check_live", return_value=(2259, "synthetic"))
    @mock.patch.object(hub, "check_bridge", side_effect=ValueError("bridge inaccessible"))
    @mock.patch.object(hub.subprocess, "run")
    def test_host_success_bridge_failure_never_starts(self, run, bridge, live, state, access):
        with self.assertRaises(ValueError):
            hub.control("start", True)
        run.assert_called_once_with(hub.COMPOSE + ["config", "--quiet"], check=True)
        bridge.assert_called_once_with((2259, "synthetic"))


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.data = {"name": "Synthetic", "protocol": 2259, "version": "synthetic",
                     "level": "World", "players": 0, "maxPlayers": 5, "gameType": 0}

    @mock.patch.object(hub.subprocess, "run")
    def test_bridge_accepts_only_matching_valid_capability(self, run):
        run.return_value.stdout = json.dumps(self.data).encode() + b"\n200"
        hub.check_bridge((2259, "synthetic"))
        self.assertIn("probe", run.call_args.args[0])
        for body, status in [
            (json.dumps(self.data), b"302"), ("not JSON", b"200"),
            (json.dumps(dict(self.data, protocol=999)), b"200"),
            (json.dumps(dict(self.data, players=True)), b"200"),
            (json.dumps(dict(self.data, maxPlayers=0)), b"200"),
            ("{}", b"200"),
        ]:
            with self.subTest(body=body, status=status):
                run.return_value.stdout = body.encode() + b"\n" + status
                with self.assertRaises(ValueError):
                    hub.check_bridge((2259, "synthetic"))

    @mock.patch.object(hub.subprocess, "run")
    def test_running_argv_uses_repeated_status_flags(self, run):
        run.return_value.stdout = b"synthetic-running-id"
        self.assertTrue(hub.broadcaster_running())
        run.assert_called_once_with(
            hub.COMPOSE + ["ps", "-q", "--status", "running", "--status", "paused",
                           "--status", "restarting", "broadcaster"],
            check=True, stdout=hub.subprocess.PIPE)
        run.return_value.stdout = b""
        self.assertFalse(hub.broadcaster_running())

    @mock.patch.object(hub.subprocess, "run")
    @mock.patch.object(hub, "read_local_capability")
    def test_pinned_protocol_mismatch_rejected(self, read, run):
        read.return_value = dict(self.data, protocol=999)
        with self.assertRaises(ValueError):
            hub.check_live()
        read.return_value = dict(self.data, protocol=2259)
        self.assertEqual(hub.check_live(), (2259, "synthetic"))

    @mock.patch.object(hub.fcntl, "flock", side_effect=BlockingIOError)
    @mock.patch.object(hub.os, "open")
    @mock.patch.object(hub.os, "fdopen")
    @mock.patch.object(hub, "control")
    def test_concurrent_control_refused(self, control, fdopen, op, flock):
        with self.assertRaises(ValueError):
            hub.controlled_action("login", True)
        control.assert_not_called()


class ForegroundTests(unittest.TestCase):
    def setUp(self):
        self.popen = self.enterContext(mock.patch.object(hub.subprocess, "Popen"))
        self.process = self.popen.return_value
        self.process.wait.return_value = 0
        self.process.poll.return_value = 0
        self.run = self.enterContext(mock.patch.object(hub.subprocess, "run"))
        self.running = self.enterContext(mock.patch.object(hub, "broadcaster_running", return_value=False))

    def assert_cleanup(self):
        self.run.assert_called_once_with(hub.COMPOSE + ["stop", "broadcaster"], check=True)
        self.running.assert_called_once_with()

    def test_normal_foreground_exit_is_stopped_and_verified(self):
        hub.foreground_login()
        self.popen.assert_called_once_with(hub.COMPOSE + ["up", "broadcaster"])
        self.assert_cleanup()

    def test_cli_failure_is_stopped_and_verified(self):
        self.process.wait.return_value = 3
        with self.assertRaises(hub.subprocess.CalledProcessError):
            hub.foreground_login()
        self.assert_cleanup()

    def test_interrupted_login_ends_cli_before_stop(self):
        sequence = []
        def wait(**kwargs):
            if not kwargs:
                raise KeyboardInterrupt
            sequence.append("wait for CLI")
            return 0
        self.process.wait.side_effect = wait
        self.process.poll.return_value = None
        self.process.terminate.side_effect = lambda: sequence.append("terminate CLI")
        self.run.side_effect = lambda *_a, **_kw: sequence.append("stop service")
        self.running.side_effect = lambda: sequence.append("verify stopped") or False
        hub.foreground_login()
        self.assertEqual(sequence, ["terminate CLI", "wait for CLI", "stop service", "verify stopped"])
        self.assert_cleanup()

    def test_launch_failure_does_not_stop_another_service(self):
        self.popen.side_effect = FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            hub.foreground_login()
        self.run.assert_not_called()
        self.running.assert_not_called()

    def test_cleanup_that_leaves_service_running_is_not_success(self):
        self.running.return_value = True
        with self.assertRaisesRegex(ValueError, "still running"):
            hub.foreground_login()
        self.assert_cleanup()


if __name__ == "__main__":
    unittest.main()
