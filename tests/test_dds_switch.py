import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "dds_switch.py"
SHELL_SH = ROOT / "shell" / "dds.sh"

spec = importlib.util.spec_from_file_location("dds_switch", SCRIPT)
mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


class TestHelpers(unittest.TestCase):
    def test_normalize_endpoint(self):
        self.assertEqual(mod.normalize_endpoint("192.168.1.102"), "tcp/192.168.1.102:7447")
        self.assertEqual(mod.normalize_endpoint("192.168.1.102:7448"), "tcp/192.168.1.102:7448")
        self.assertEqual(mod.normalize_endpoint("tcp/10.0.0.2:7449"), "tcp/10.0.0.2:7449")
        self.assertEqual(mod.normalize_endpoint("[::1]"), "tcp/[::1]:7447")
        self.assertEqual(mod.normalize_endpoint("[::1]:8000"), "tcp/[::1]:8000")
        with self.assertRaises(ValueError):
            mod.normalize_endpoint("http/192.168.1.102:7447")
        with self.assertRaises(ValueError):
            mod.normalize_endpoint("192.168.1.102:99999")

    def test_normalize_mode(self):
        self.assertEqual(mod.normalize_mode("zenoh"), "zenoh")
        self.assertEqual(mod.normalize_mode("rmw_fastrtps_cpp"), "fastdds")
        self.assertEqual(mod.normalize_mode("dds"), "fastdds")
        self.assertEqual(mod.normalize_mode("cyclone"), "cyclonedds")
        with self.assertRaises(ValueError):
            mod.normalize_mode("unknown_rmw")

    def test_validate_domain_id(self):
        self.assertIsNone(mod.validate_domain_id("default"))
        self.assertEqual(mod.validate_domain_id("42"), 42)
        self.assertEqual(mod.validate_domain_id("0"), 0)
        with self.assertRaises(ValueError):
            mod.validate_domain_id("300")

    def test_disp_width_and_render_box(self):
        self.assertEqual(mod.disp_width("中文ab"), 6)
        self.assertEqual(mod.disp_width("\x1b[32m✓\x1b[0m 中文"), 6)
        box = mod.render_box("标题", ["内容", "---", "second line"], min_width=20)
        lines = box.splitlines()
        self.assertEqual(len(lines), 5)
        self.assertEqual(mod.disp_width(lines[0]), mod.disp_width(lines[-1]))

    def test_compute_env_humble_vs_jazzy(self):
        exp_h, uns_h = mod.compute_env_vars(
            "fastdds",
            zenoh_config_path=None,
            cyclonedds_uri=None,
            domain_id=10,
            localhost_only=1,
            discovery_range=None,
            ros_distro="humble",
        )
        self.assertEqual(exp_h["RMW_IMPLEMENTATION"], "rmw_fastrtps_cpp")
        self.assertEqual(exp_h["ROS_DOMAIN_ID"], "10")
        self.assertEqual(exp_h["ROS_LOCALHOST_ONLY"], "1")
        self.assertIn("ZENOH_SESSION_CONFIG_URI", uns_h)
        self.assertIn("CYCLONEDDS_URI", uns_h)
        self.assertIn("ROS_AUTOMATIC_DISCOVERY_RANGE", uns_h)

        exp_j, uns_j = mod.compute_env_vars(
            "zenoh",
            zenoh_config_path="/tmp/z.json5",
            cyclonedds_uri=None,
            domain_id=None,
            localhost_only=1,
            discovery_range=None,
            ros_distro="jazzy",
        )
        self.assertEqual(exp_j["ZENOH_SESSION_CONFIG_URI"], "/tmp/z.json5")
        self.assertEqual(exp_j["ROS_AUTOMATIC_DISCOVERY_RANGE"], "LOCALHOST")
        self.assertIn("ROS_LOCALHOST_ONLY", uns_j)
        self.assertIn("ROS_DOMAIN_ID", uns_j)

    def test_parse_json5_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test.json5"
            p.write_text(
                '{\n  // comment tcp/0.0.0.0:1111\n  mode: "client",\n'
                '  /* block comment */\n  connect: { endpoints: ["tcp/192.168.1.102:7447"] }\n}\n',
                encoding="utf-8",
            )
            self.assertEqual(mod.parse_json5_endpoints(p), ["tcp/192.168.1.102:7447"])

    def test_ensure_rmw_missing_noninteractive(self):
        with mock.patch.object(mod, "is_rmw_installed", return_value=False):
            ok, msg = mod.ensure_rmw_installed("cyclonedds", "humble", allow_prompt=False)
            self.assertFalse(ok)
            self.assertIn("ros-humble-rmw-cyclonedds-cpp", msg)


class TestWorkflows(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.home = Path(self.td.name)
        self.env = dict(os.environ)
        self.env["HOME"] = str(self.home)
        self.env["DDS_SWITCH_CONFIG_DIR"] = str(self.home / ".config" / "dds-switch")
        self.env["DDS_SWITCH_ZENOH_DIR"] = str(self.home / ".config" / "zenoh")
        self.env["DDS_SWITCH_BASHRC"] = str(self.home / ".bashrc")
        self.env["DDS_SWITCH_SHELL_SCRIPT"] = str(SHELL_SH)
        self.env["ROS_DISTRO"] = "humble"
        self.env["NO_COLOR"] = "1"

        (self.home / ".bashrc").write_text(
            "export FOO=bar\n"
            "export RMW_IMPLEMENTATION=rmw_zenoh_cpp\n"
            "export ZENOH_SESSION_CONFIG_URI=$HOME/.config/zenoh/rmw_laptop.json5\n"
            "export ROS_LOCALHOST_ONLY=0\n"
            "sb() {\n"
            "    export ROS_MASTER_URI=http://192.168.1.102:11311\n"
            "    export ROS_LOCALHOST_ONLY=0\n"
            "}\n"
            "# >>> ros2-rmw-switch >>>\n"
            'source "$HOME/.config/ros2-rmw-switch/env.bash"\n'
            'export PATH="$HOME/.local/bin:$PATH"\n'
            "# <<< ros2-rmw-switch <<<\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.td.cleanup()

    def _run_py(self, *args, stdin=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=self.env,
            stdin=stdin,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_init_and_bashrc_migration(self):
        r = self._run_py("init", "--role", "laptop", "--host-ip", "192.168.1.102")
        self.assertEqual(r.returncode, 0, r.stderr)
        bashrc = (self.home / ".bashrc").read_text(encoding="utf-8")
        self.assertIn("# [migrated to dds-switch] export RMW_IMPLEMENTATION=rmw_zenoh_cpp", bashrc)
        self.assertIn("    export ROS_LOCALHOST_ONLY=0", bashrc)
        self.assertNotIn("# >>> ros2-rmw-switch >>>", bashrc)
        self.assertIn("# >>> dds-switch >>>", bashrc)
        backups = list((self.home / ".config" / "dds-switch").glob("bashrc.backup.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(mod.parse_json5_endpoints(self.home / ".config" / "zenoh" / "rmw_laptop.json5"), ["tcp/192.168.1.102:7447"])

    def test_host_presets_and_global_vs_temp_switch(self):
        self.assertEqual(self._run_py("init", "--role", "laptop").returncode, 0)
        self.assertEqual(self._run_py("host", "add", "custA", "192.168.10.50:7448").returncode, 0)
        self.assertEqual(self._run_py("use", "zenoh", "--host", "custA", "--no-daemon-stop", "--skip-install-prompt").returncode, 0)

        env_file = self.home / ".config" / "dds-switch" / "current.env"
        saved = mod.parse_env_file(env_file)
        self.assertEqual(saved["RMW_IMPLEMENTATION"], "rmw_zenoh_cpp")
        self.assertEqual(mod.parse_json5_endpoints(self.home / ".config" / "zenoh" / "rmw_laptop.json5"), ["tcp/192.168.10.50:7448"])

        emit = self.home / "emit.sh"
        r = self._run_py("--emit-shell", str(emit), "temp", "fastdds", "--domain", "33", "--no-daemon-stop")
        self.assertEqual(r.returncode, 0, r.stderr)
        emitted = mod.parse_env_file(emit)
        self.assertEqual(emitted["RMW_IMPLEMENTATION"], "rmw_fastrtps_cpp")
        self.assertEqual(emitted["ROS_DOMAIN_ID"], "33")
        self.assertIsNone(emitted["ZENOH_SESSION_CONFIG_URI"])
        self.assertEqual(mod.parse_env_file(env_file)["RMW_IMPLEMENTATION"], "rmw_zenoh_cpp")

        self.assertEqual(self._run_py("host", "rm", "default").returncode, 0)
        self.assertNotEqual(self._run_py("host", "rm", "custA").returncode, 0)

    def test_clean_backups_keep_and_all(self):
        cfg_dir = self.home / ".config" / "dds-switch"
        tmp_dir = cfg_dir / "tmp"
        tmp_dir.mkdir(parents=True)
        for i in range(3):
            p = cfg_dir / f"bashrc.backup.2026122{i}_100000"
            p.write_text("bak", encoding="utf-8")
            os.utime(p, (1000 + i * 10, 1000 + i * 10))
        (tmp_dir / "rmw_laptop_old.json5").write_text("{}", encoding="utf-8")

        r = self._run_py("clean", "--keep", "1", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(list(cfg_dir.glob("bashrc.backup.*"))), 1)
        self.assertEqual(list(tmp_dir.glob("*")), [])

        r = self._run_py("clean", "--all", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(cfg_dir.glob("bashrc.backup.*")), [])

    def test_shell_wrapper_live_env_update(self):
        self.assertEqual(self._run_py("init", "--role", "laptop").returncode, 0)
        bash_cmd = (
            f'source "{SHELL_SH}"; '
            'dds use zenoh --no-daemon-stop --skip-install-prompt >/dev/null && '
            'echo "GLOBAL:$RMW_IMPLEMENTATION:$ZENOH_SESSION_CONFIG_URI"; '
            'dds temp cyclonedds --domain 7 --cyclonedds-uri none --no-daemon-stop --skip-install-prompt >/dev/null && '
            'echo "TEMP:$RMW_IMPLEMENTATION:${ZENOH_SESSION_CONFIG_URI:-UNSET}:$ROS_DOMAIN_ID"; '
            'dds use fastdds --no-daemon-stop >/dev/null && '
            'echo "FAST:$RMW_IMPLEMENTATION:${ZENOH_SESSION_CONFIG_URI:-UNSET}"'
        )
        r = subprocess.run(["bash", "-c", bash_cmd], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertTrue(lines[0].startswith("GLOBAL:rmw_zenoh_cpp:"))
        self.assertEqual(lines[1], "TEMP:rmw_cyclonedds_cpp:UNSET:7")
        self.assertEqual(lines[2], "FAST:rmw_fastrtps_cpp:UNSET")

    def test_robot_role_init_and_zenoh_loopback(self):
        r = self._run_py("init", "--role", "robot", "--listen-port", "7450")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(mod.parse_json5_endpoints(self.home / ".config" / "zenoh" / "router.json5"), ["tcp/0.0.0.0:7450"])
        self.assertEqual(mod.parse_json5_endpoints(self.home / ".config" / "zenoh" / "rmw_robot.json5"), ["tcp/127.0.0.1:7450"])
        cfg = json.loads((self.home / ".config" / "dds-switch" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["role"], "robot")
        self.assertTrue(cfg["manage_service"])

    def test_first_init_requires_role_noninteractive(self):
        r = self._run_py("init", stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--role", r.stderr)
        # Once initialized, subsequent `dds init` keeps existing role.
        self.assertEqual(self._run_py("init", "--role", "laptop").returncode, 0)
        self.assertEqual(self._run_py("init", stdin=subprocess.DEVNULL).returncode, 0)


if __name__ == "__main__":
    unittest.main()
