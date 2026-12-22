#!/usr/bin/env python3
"""ROS 2 DDS / Zenoh switcher CLI and interactive menu (stdlib only)."""

from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

APP_NAME = "dds-switch"
MANAGED_START = "# >>> dds-switch >>>"
MANAGED_END = "# <<< dds-switch <<<"
LEGACY_BLOCKS = (
    ("# >>> ros2-rmw-switch >>>", "# <<< ros2-rmw-switch <<<"),
)

DEFAULT_ENDPOINT = "tcp/192.168.1.102:7447"
DEFAULT_PORT = 7447
DEFAULT_LISTEN = "tcp/0.0.0.0:7447"
DEFAULT_SERVICE = "zenoh-router.service"

MODE_TO_RMW = {
    "zenoh": "rmw_zenoh_cpp",
    "fastdds": "rmw_fastrtps_cpp",
    "cyclonedds": "rmw_cyclonedds_cpp",
}
RMW_TO_MODE = {v: k for k, v in MODE_TO_RMW.items()}
MODE_TO_APT_SUFFIX = {
    "zenoh": "rmw-zenoh-cpp",
    "fastdds": "rmw-fastrtps-cpp",
    "cyclonedds": "rmw-cyclonedds-cpp",
}
MODE_ALIASES = {
    "zenoh": "zenoh",
    "z": "zenoh",
    "rmw_zenoh_cpp": "zenoh",
    "fastdds": "fastdds",
    "fastrtps": "fastdds",
    "dds": "fastdds",
    "f": "fastdds",
    "rmw_fastrtps_cpp": "fastdds",
    "cyclonedds": "cyclonedds",
    "cyclone": "cyclonedds",
    "c": "cyclonedds",
    "rmw_cyclonedds_cpp": "cyclonedds",
}
VALID_DISCOVERY_RANGES = ("SUBNET", "LOCALHOST", "OFF", "SYSTEM_DEFAULT")

MIGRATE_RE = re.compile(
    r"^(?:export\s+(?:RMW_IMPLEMENTATION|ZENOH_SESSION_CONFIG_URI|CYCLONEDDS_URI|"
    r"ROS_DOMAIN_ID|ROS_LOCALHOST_ONLY|ROS_AUTOMATIC_DISCOVERY_RANGE)=.*|"
    r"unset\s+(?:RMW_IMPLEMENTATION|ZENOH_SESSION_CONFIG_URI|CYCLONEDDS_URI|"
    r"ROS_DOMAIN_ID|ROS_LOCALHOST_ONLY|ROS_AUTOMATIC_DISCOVERY_RANGE)\b.*)$"
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# ── Catppuccin Mocha soft palette (with graceful fallback) ──────────────────
_FORCE_COLOR = os.environ.get("DDS_SWITCH_FORCE_COLOR") == "1"
_USE_COLOR = _FORCE_COLOR or (
    sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
)
_COLORTERM = os.environ.get("COLORTERM", "").lower()
_TRUECOLOR = _FORCE_COLOR or ("truecolor" in _COLORTERM or "24bit" in _COLORTERM)


def _fg(rgb: Tuple[int, int, int], fallback: str, text: str, *, bold_on: bool = False) -> str:
    if not _USE_COLOR:
        return text
    prefix = "\x1b[1;" if bold_on else "\x1b["
    if _TRUECOLOR:
        r, g, b = rgb
        return f"{prefix}38;2;{r};{g};{b}m{text}\x1b[0m"
    return f"{prefix}{fallback}m{text}\x1b[0m"


def _bg_fg(bg: Tuple[int, int, int], fg: Tuple[int, int, int], fallback: str, text: str) -> str:
    if not _USE_COLOR:
        return text
    if _TRUECOLOR:
        br, bgc, bb = bg
        fr, fgc, fb = fg
        return f"\x1b[1;48;2;{br};{bgc};{bb};38;2;{fr};{fgc};{fb}m{text}\x1b[0m"
    return f"\x1b[1;{fallback}m{text}\x1b[0m"


def c_mauve(t: str, b: bool = False) -> str:
    return _fg((203, 166, 247), "35", t, bold_on=b)


def c_blue(t: str, b: bool = False) -> str:
    return _fg((137, 180, 250), "34", t, bold_on=b)


def c_teal(t: str, b: bool = False) -> str:
    return _fg((148, 226, 213), "36", t, bold_on=b)


def c_green(t: str, b: bool = False) -> str:
    return _fg((166, 227, 161), "32", t, bold_on=b)


def c_yellow(t: str, b: bool = False) -> str:
    return _fg((249, 226, 175), "33", t, bold_on=b)


def c_red(t: str, b: bool = False) -> str:
    return _fg((243, 139, 168), "31", t, bold_on=b)


def c_text(t: str, b: bool = False) -> str:
    return _fg((205, 214, 244), "37", t, bold_on=b)


def c_sub(t: str) -> str:
    return _fg((166, 173, 200), "90", t)


def c_dim(t: str) -> str:
    return _fg((108, 112, 134), "90", t)


def c_border(t: str) -> str:
    return _fg((88, 91, 112), "90", t)


def mode_badge(mode: str) -> str:
    m = mode.lower()
    if m == "zenoh":
        return _bg_fg((49, 41, 68), (203, 166, 247), "35", " ● ZENOH ")
    if m == "fastdds":
        return _bg_fg((34, 48, 72), (137, 180, 250), "34", " ● FASTDDS ")
    if m == "cyclonedds":
        return _bg_fg((32, 56, 58), (148, 226, 213), "36", " ● CYCLONEDDS ")
    return _bg_fg((58, 59, 75), (205, 214, 244), "37", f" ● {mode.upper()} ")


def mode_color(mode: str, text: str) -> str:
    m = mode.lower()
    if m == "zenoh":
        return c_mauve(text, True)
    if m == "fastdds":
        return c_blue(text, True)
    if m == "cyclonedds":
        return c_teal(text, True)
    return c_text(text, True)


def disp_width(text: str) -> int:
    plain = ANSI_RE.sub("", text)
    width = 0
    for ch in plain:
        if unicodedata.combining(ch):
            continue
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            width += 2
        else:
            width += 1
    return width


def pad_right(text: str, target_width: int) -> str:
    diff = target_width - disp_width(text)
    return text + (" " * diff if diff > 0 else "")


def render_box(title: str, lines: List[str], *, min_width: int = 56, padding: int = 2) -> str:
    """Render a rounded Unicode card box with proper CJK + ANSI alignment."""
    inner_w = max(min_width, max((disp_width(ln) for ln in lines), default=0))
    if title:
        inner_w = max(inner_w, disp_width(title) + 4)
    total_w = inner_w + padding * 2

    if title:
        t_part = f" {title} "
        rem = total_w - 2 - disp_width(t_part)
        top = c_border("╭──") + t_part + c_border("─" * max(0, rem) + "╮")
    else:
        top = c_border("╭" + "─" * total_w + "╮")

    body: List[str] = []
    pad_s = " " * padding
    for ln in lines:
        if ln == "---":
            body.append(c_border("├" + "─" * total_w + "┤"))
        else:
            body.append(c_border("│") + pad_s + pad_right(ln, inner_w) + pad_s + c_border("│"))

    bottom = c_border("╰" + "─" * total_w + "╯")
    return "\n".join([top, *body, bottom])


def human_size(num_bytes: int) -> str:
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{num_bytes} B"


@dataclasses.dataclass
class Paths:
    home: Path
    config_dir: Path
    config_file: Path
    env_file: Path
    tmp_dir: Path
    zenoh_dir: Path
    bashrc: Path
    shell_script: Path

    @classmethod
    def from_env(cls, shell_script_override: Optional[str] = None) -> "Paths":
        home = Path(os.environ.get("HOME", str(Path.home()))).expanduser()
        config_dir = Path(os.environ.get("DDS_SWITCH_CONFIG_DIR", home / ".config" / APP_NAME)).expanduser()
        zenoh_dir = Path(os.environ.get("DDS_SWITCH_ZENOH_DIR", home / ".config" / "zenoh")).expanduser()
        bashrc = Path(os.environ.get("DDS_SWITCH_BASHRC", home / ".bashrc")).expanduser()
        if shell_script_override:
            shell_script = Path(shell_script_override).expanduser()
        elif os.environ.get("DDS_SWITCH_SHELL_SCRIPT"):
            shell_script = Path(os.environ["DDS_SWITCH_SHELL_SCRIPT"]).expanduser()
        else:
            default_installed = home / ".local" / "share" / APP_NAME / "shell" / "dds.sh"
            repo_relative = Path(__file__).resolve().parent.parent / "shell" / "dds.sh"
            shell_script = default_installed if default_installed.exists() else repo_relative
        return cls(
            home=home,
            config_dir=config_dir,
            config_file=config_dir / "config.json",
            env_file=config_dir / "current.env",
            tmp_dir=config_dir / "tmp",
            zenoh_dir=zenoh_dir,
            bashrc=bashrc,
            shell_script=shell_script,
        )


def atomic_write(path: Path, content: str, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def normalize_mode(raw: str) -> str:
    key = raw.strip().lower()
    if key in MODE_ALIASES:
        return MODE_ALIASES[key]
    raise ValueError(f"不支持的模式：{raw!r}（可选：zenoh, fastdds, cyclonedds）")


def _validate_port(port_s: str) -> int:
    try:
        port = int(port_s)
    except ValueError as exc:
        raise ValueError(f"无效端口：{port_s!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"端口超出范围（1-65535）：{port}")
    return port


def normalize_endpoint(raw: str, default_port: int = DEFAULT_PORT) -> str:
    value = raw.strip()
    if not value:
        raise ValueError("Zenoh 地址不能为空")
    if "/" in value:
        proto, rest = value.split("/", 1)
        if proto not in ("tcp", "udp", "quic", "ws", "wss"):
            raise ValueError(f"不支持的协议：{proto}（示例：tcp/192.168.1.102:7447）")
        host_port = rest
    else:
        proto = "tcp"
        host_port = value

    if host_port.startswith("["):
        if "]:" in host_port:
            host, port_s = host_port[1:].rsplit("]:", 1)
            port = _validate_port(port_s)
            return f"{proto}/[{host}]:{port}"
        if host_port.endswith("]"):
            return f"{proto}/{host_port}:{default_port}"
        raise ValueError(f"无效的 IPv6 地址：{raw!r}")

    if ":" in host_port:
        host, port_s = host_port.rsplit(":", 1)
        port = _validate_port(port_s)
    else:
        host = host_port
        port = default_port

    if not host or any(ch.isspace() for ch in host):
        raise ValueError(f"无效的主机地址：{raw!r}")
    return f"{proto}/{host}:{port}"


def parse_endpoint_host_port(endpoint: str) -> Tuple[str, int]:
    ep = normalize_endpoint(endpoint)
    _, rest = ep.split("/", 1)
    if rest.startswith("["):
        host, port_s = rest[1:].rsplit("]:", 1)
        return host, int(port_s)
    host, port_s = rest.rsplit(":", 1)
    return host, int(port_s)


def validate_domain_id(raw: Optional[str]) -> Optional[int]:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s in ("", "none", "default", "unset", "auto"):
        return None
    try:
        val = int(s)
    except ValueError as exc:
        raise ValueError(f"无效的 ROS_DOMAIN_ID：{raw!r}（应为 0-232 的整数或 default）") from exc
    if not (0 <= val <= 232):
        raise ValueError(f"ROS_DOMAIN_ID 超出常见范围（0-232）：{val}")
    return val


def normalize_cyclonedds_uri(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    s = raw.strip()
    if s.lower() in ("", "none", "unset", "default"):
        return None
    if s.startswith("file://") or s.startswith("<"):
        return s
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = p.resolve()
    return f"file://{p}"


def detect_ros_distro(environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    env = environ if environ is not None else os.environ
    distro = env.get("ROS_DISTRO")
    if distro:
        return distro.strip().lower()
    opt_ros = Path("/opt/ros")
    if opt_ros.is_dir():
        found = sorted(p.name for p in opt_ros.iterdir() if p.is_dir() and (p / "setup.bash").exists())
        if found:
            return found[0]
    return None


ZENOH_RELEASES_URL = "https://github.com/eclipse-zenoh/zenoh/releases"
ZENOH_ECLIPSE_MIRROR_172 = "https://download.eclipse.org/zenoh/zenoh/1.7.2/"


def prompt_role() -> str:
    """Interactively ask the user to choose host (robot) or client (laptop)."""
    if not sys.stdin.isatty():
        raise ValueError("首次初始化必须手动指定节点类型：请传入 --role robot（小车主机）或 --role laptop（笔记本从机）")
    lines = [
        f"{c_mauve('[1]', True)}  主机 (robot / Router)   {c_dim('小车端：运行 zenohd，本机节点连 127.0.0.1')}",
        f"{c_blue('[2]', True)}  从机 (laptop / Client)  {c_dim('笔记本端：连接指定小车 IP')}",
    ]
    print(render_box(c_teal("请选择本机节点类型", True), lines, min_width=54))
    while True:
        ans = _prompt("请选择 [1-2]")
        if ans in ("1", "robot"):
            return "robot"
        if ans in ("2", "laptop"):
            return "laptop"
        print(c_red("  无效选项，请输入 1 或 2。"))


def role_label(role: str) -> str:
    if role == "robot":
        return "主机 (robot / Router)"
    return "从机 (laptop / Client)"


def default_config(paths: Paths, role: str = "laptop") -> Dict[str, Any]:
    r = role
    cyclone_xml = paths.home / ".config" / "cyclonedds" / "cyclonedds.xml"
    cyclone_uri = f"file://{cyclone_xml}" if cyclone_xml.exists() else None
    client_name = "rmw_robot.json5" if r == "robot" else "rmw_laptop.json5"
    return {
        "role": r,
        "mode": "zenoh" if r == "robot" else "fastdds",
        "active_host": "default",
        "hosts": {"default": DEFAULT_ENDPOINT},
        "cyclonedds_uri": cyclone_uri,
        "zenoh_router_config": str(paths.zenoh_dir / "router.json5"),
        "zenoh_client_config": str(paths.zenoh_dir / client_name),
        "zenoh_listen": DEFAULT_LISTEN,
        "domain_id": None,
        "localhost_only": 0,
        "discovery_range": None,
        "manage_service": (r == "robot"),
        "service_name": DEFAULT_SERVICE,
    }


def load_config(paths: Paths) -> Dict[str, Any]:
    if not paths.config_file.exists():
        return default_config(paths, role="laptop")
    with paths.config_file.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    base = default_config(paths, role=data.get("role") or "laptop")
    base.update(data)
    if not isinstance(base.get("hosts"), dict) or not base["hosts"]:
        base["hosts"] = {"default": DEFAULT_ENDPOINT}
    if base.get("active_host") not in base["hosts"]:
        base["active_host"] = next(iter(base["hosts"].keys()))
    return base


def save_config(paths: Paths, cfg: Dict[str, Any]) -> None:
    atomic_write(paths.config_file, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")


def render_router_json5(listen_endpoint: str) -> str:
    ep = normalize_endpoint(listen_endpoint)
    return (
        "{\n"
        "  // 模式：路由器（负责流量转发和节点发现）\n"
        '  mode: "router",\n\n'
        "  // 监听配置\n"
        "  listen: {\n"
        "    endpoints: [" + json.dumps(ep) + "]\n"
        "  }\n"
        "}\n"
    )


def render_client_json5(connect_endpoint: str, comment: str) -> str:
    ep = normalize_endpoint(connect_endpoint)
    return (
        "{\n"
        f"  // {comment}\n"
        '  mode: "client",\n\n'
        "  connect: {\n"
        "    endpoints: [" + json.dumps(ep) + "]\n"
        "  }\n"
        "}\n"
    )


def parse_json5_endpoints(path: Path) -> List[str]:
    text = path.read_text(encoding="utf-8")
    cleaned = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", text, flags=re.S)
    match = re.search(r"endpoints\s*:\s*\[([^\]]*)\]", cleaned)
    if not match:
        return []
    pairs = re.findall(r'"([^"]+)"|\'([^\']+)\'', match.group(1))
    return [a or b for a, b in pairs]


def apt_package_name(mode: str, ros_distro: Optional[str]) -> Optional[str]:
    suffix = MODE_TO_APT_SUFFIX.get(mode)
    if not suffix or not ros_distro:
        return None
    return f"ros-{ros_distro}-{suffix}"


def is_rmw_installed(mode: str, ros_distro: Optional[str]) -> Optional[bool]:
    """Return True if installed, False if definitely missing, None if unable to verify."""
    rmw = MODE_TO_RMW[mode]
    pkg = apt_package_name(mode, ros_distro)

    # First check dpkg when available (fast & does not require ROS Python env).
    if pkg and shutil.which("dpkg-query") is not None:
        proc = subprocess.run(
            ["dpkg-query", "-W", "-f=${Status}", pkg],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and "install ok installed" in proc.stdout:
            return True

    # Fallback: check via ROS 2 rclpy loader if sourced (covers source-built rmw_zenoh_cpp).
    if shutil.which("ros2") is not None:
        probe_env = dict(os.environ)
        probe_env["RMW_IMPLEMENTATION"] = rmw
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os; from rclpy.utilities import get_rmw_implementation_identifier as f; "
                "assert f() == os.environ['RMW_IMPLEMENTATION']",
            ],
            env=probe_env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0:
            return True
        return False

    if pkg and shutil.which("dpkg-query") is not None:
        return False
    return None


def ensure_rmw_installed(mode: str, ros_distro: Optional[str], *, allow_prompt: bool = True) -> Tuple[bool, str]:
    """Verify RMW package exists; prompt to apt-install when missing in interactive mode."""
    if mode == "fastdds":
        return True, ""
    installed = is_rmw_installed(mode, ros_distro)
    if installed is True or installed is None:
        return True, ""

    pkg = apt_package_name(mode, ros_distro) or f"ros-<distro>-{MODE_TO_APT_SUFFIX[mode]}"
    warn_lines = [
        f"{c_yellow('!')} 未检测到 {c_text(MODE_TO_RMW[mode], True)}（APT 包：{c_teal(pkg)}）",
        f"  安装命令：{c_text(f'sudo apt install -y {pkg}')}",
    ]
    print(render_box(c_yellow("缺少 RMW 依赖"), warn_lines))

    if not (allow_prompt and sys.stdin.isatty() and ros_distro and shutil.which("apt") is not None):
        return False, f"请先安装 {pkg} 后再切换到 {mode}"

    ans = _prompt(f"是否立即安装 {pkg}？ [y/N]", "n").lower()
    if ans not in ("y", "yes"):
        return False, f"已取消安装，未切换到 {mode}"

    cmd = ["apt", "install", "-y", pkg] if os.geteuid() == 0 else ["sudo", "apt", "install", "-y", pkg]
    proc = subprocess.run(cmd)
    if proc.returncode == 0:
        print(f"  {c_green('✓')} 已安装 {pkg}")
        return True, ""
    return False, f"安装 {pkg} 失败；可先运行 `sudo apt update` 后重试"


def compute_env_vars(
    mode: str,
    *,
    zenoh_config_path: Optional[str],
    cyclonedds_uri: Optional[str],
    domain_id: Optional[int],
    localhost_only: Optional[int],
    discovery_range: Optional[str],
    ros_distro: Optional[str],
) -> Tuple[Dict[str, str], List[str]]:
    exports: Dict[str, str] = {"RMW_IMPLEMENTATION": MODE_TO_RMW[mode]}
    unsets: List[str] = []

    if mode == "zenoh":
        if not zenoh_config_path:
            raise ValueError("Zenoh 模式缺少配置文件路径")
        exports["ZENOH_SESSION_CONFIG_URI"] = zenoh_config_path
    else:
        unsets.append("ZENOH_SESSION_CONFIG_URI")

    if mode == "cyclonedds" and cyclonedds_uri:
        exports["CYCLONEDDS_URI"] = cyclonedds_uri
    else:
        unsets.append("CYCLONEDDS_URI")

    if domain_id is not None:
        exports["ROS_DOMAIN_ID"] = str(domain_id)
    else:
        unsets.append("ROS_DOMAIN_ID")

    is_jazzy_plus = ros_distro in ("jazzy", "kilted", "rolling")
    if is_jazzy_plus:
        unsets.append("ROS_LOCALHOST_ONLY")
        if discovery_range:
            exports["ROS_AUTOMATIC_DISCOVERY_RANGE"] = discovery_range
        elif localhost_only == 1:
            exports["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
        elif localhost_only == 0:
            exports["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "SUBNET"
        else:
            unsets.append("ROS_AUTOMATIC_DISCOVERY_RANGE")
    else:
        unsets.append("ROS_AUTOMATIC_DISCOVERY_RANGE")
        if localhost_only in (0, 1):
            exports["ROS_LOCALHOST_ONLY"] = str(localhost_only)
        else:
            unsets.append("ROS_LOCALHOST_ONLY")

    return exports, unsets


def render_shell_env(exports: Dict[str, str], unsets: List[str], header: Optional[str] = None) -> str:
    lines: List[str] = []
    if header:
        lines.append(header)
    for k, v in exports.items():
        lines.append(f"export {k}={shlex.quote(v)}")
    for k in unsets:
        lines.append(f"unset {k}")
    return "\n".join(lines) + "\n"


def parse_env_file(path: Path) -> Dict[str, Optional[str]]:
    result: Dict[str, Optional[str]] = {}
    if not path.exists():
        return result
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line:
            key, val = line[len("export "):].split("=", 1)
            key = key.strip()
            try:
                parts = shlex.split(val)
                parsed = parts[0] if parts else ""
            except ValueError:
                parsed = val.strip().strip('"').strip("'")
            result[key] = parsed
        elif line.startswith("unset "):
            result[line[len("unset "):].strip()] = None
    return result


def emit_shell(emit_path: Optional[str], shell_text: str) -> None:
    if emit_path:
        atomic_write(Path(emit_path), shell_text)


def stop_ros2_daemon(env: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    if shutil.which("ros2") is None:
        return True, "未检测到 ros2 命令（已跳过 daemon 重启）"
    try:
        proc = subprocess.run(["ros2", "daemon", "stop"], env=env, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return False, "ros2 daemon stop 超时"
    except OSError as exc:
        return False, f"执行 ros2 daemon stop 失败：{exc}"
    if proc.returncode == 0:
        return True, "已停止 ROS 2 daemon"
    out = (proc.stderr or proc.stdout).strip()
    return False, f"ros2 daemon stop 返回非零（{proc.returncode}）：{out}"


def service_exists(service_name: str) -> bool:
    if Path("/etc/systemd/system", service_name).exists():
        return True
    if shutil.which("systemctl") is None:
        return False
    proc = subprocess.run(["systemctl", "list-unit-files", service_name], capture_output=True, text=True, timeout=5)
    return proc.returncode == 0 and service_name in proc.stdout


def query_service_state(service_name: str) -> Tuple[str, str]:
    if shutil.which("systemctl") is None:
        return "unknown", "unknown"
    try:
        act = subprocess.run(["systemctl", "is-active", service_name], capture_output=True, text=True, timeout=5).stdout.strip() or "unknown"
        en = subprocess.run(["systemctl", "is-enabled", service_name], capture_output=True, text=True, timeout=5).stdout.strip() or "unknown"
        return act, en
    except Exception:
        return "unknown", "unknown"


def manage_router_service(service_name: str, should_run: bool) -> Tuple[bool, str]:
    if not service_exists(service_name):
        return True, f"未检测到 {service_name}（已跳过服务管理）"
    act, _ = query_service_state(service_name)
    if should_run and act == "active":
        return True, f"{service_name} 已在运行"
    if not should_run and act in ("inactive", "failed", "deactivating"):
        return True, f"{service_name} 已停止"

    action = "start" if should_run else "stop"
    cmd_base = ["systemctl", action, service_name]
    if os.geteuid() == 0:
        cmd = cmd_base
    elif sys.stdin.isatty():
        cmd = ["sudo", *cmd_base]
    else:
        cmd = ["sudo", "-n", *cmd_base]

    try:
        proc = subprocess.run(cmd, capture_output=not (sys.stdin.isatty() and os.geteuid() != 0), text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False, f"执行 {action} {service_name} 超时，请手动运行：sudo systemctl {action} {service_name}"
    except OSError as exc:
        return False, f"无法管理 {service_name}：{exc}"

    if proc.returncode == 0:
        return True, f"已{('启动' if should_run else '停止')} {service_name}"
    return False, f"需要权限才能 {action} {service_name}，请手动执行：sudo systemctl {action} {service_name}"


def tcp_check(host: str, port: int, timeout: float = 2.0) -> Tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"TCP {host}:{port} 可达"
    except OSError as exc:
        return False, f"TCP {host}:{port} 不可达（{exc}）"


def resolve_host_endpoint(cfg: Dict[str, Any], host_arg: Optional[str]) -> Tuple[str, str]:
    hosts = cfg.get("hosts", {})
    if host_arg is None:
        name = cfg.get("active_host", "default")
        if name in hosts:
            return name, normalize_endpoint(hosts[name])
        first = next(iter(hosts.keys()))
        return first, normalize_endpoint(hosts[first])
    if host_arg in hosts:
        return host_arg, normalize_endpoint(hosts[host_arg])
    return host_arg, normalize_endpoint(host_arg)


def apply_switch(
    paths: Paths,
    mode: str,
    *,
    host_arg: Optional[str] = None,
    domain_arg: Optional[str] = None,
    localhost_arg: Optional[int] = None,
    discovery_range_arg: Optional[str] = None,
    cyclonedds_uri_arg: Optional[str] = None,
    session_only: bool = False,
    stop_daemon: bool = True,
    control_service: bool = True,
    run_check_after: bool = False,
    check_install: bool = True,
    skip_install_prompt: bool = False,
    emit_path: Optional[str] = None,
) -> int:
    cfg = load_config(paths)
    mode = normalize_mode(mode)
    role = cfg.get("role", "laptop")
    ros_distro = detect_ros_distro()

    if check_install:
        ok, err = ensure_rmw_installed(mode, ros_distro, allow_prompt=not skip_install_prompt)
        if not ok:
            print(c_red(f"✗ {err}"), file=sys.stderr)
            return 1

    domain_id = cfg.get("domain_id") if domain_arg is None else validate_domain_id(domain_arg)
    localhost_only = cfg.get("localhost_only", 0) if localhost_arg is None else localhost_arg
    discovery_range = cfg.get("discovery_range") if discovery_range_arg is None else discovery_range_arg.upper()
    if discovery_range is not None and discovery_range not in VALID_DISCOVERY_RANGES:
        raise ValueError(f"无效的 ROS_AUTOMATIC_DISCOVERY_RANGE：{discovery_range}")

    cyclonedds_uri = normalize_cyclonedds_uri(cyclonedds_uri_arg) if cyclonedds_uri_arg is not None else cfg.get("cyclonedds_uri")

    zenoh_cfg_path = str(Path(cfg["zenoh_client_config"]).expanduser())
    host_label = None
    endpoint = None

    if mode == "zenoh":
        if role == "robot":
            if shutil.which("zenohd") is None:
                print(
                    c_yellow(
                        f"! 未在 PATH 中找到 zenohd，请从 {ZENOH_ECLIPSE_MIRROR_172} "
                        f"或 {ZENOH_RELEASES_URL} 下载独立二进制并放入 /usr/local/bin/zenohd"
                    )
                )
            listen_ep = normalize_endpoint(cfg.get("zenoh_listen", DEFAULT_LISTEN))
            _, listen_port = parse_endpoint_host_port(listen_ep)
            endpoint = f"tcp/127.0.0.1:{listen_port}"
            host_label = "local-router"
            if session_only:
                paths.tmp_dir.mkdir(parents=True, exist_ok=True)
                fd, tmp_json = tempfile.mkstemp(prefix="rmw_robot_", suffix=".json5", dir=str(paths.tmp_dir))
                os.close(fd)
                zenoh_cfg_path = tmp_json
                atomic_write(Path(zenoh_cfg_path), render_client_json5(endpoint, "临时主机端 Zenoh Client 配置"))
            elif not Path(zenoh_cfg_path).exists():
                atomic_write(Path(zenoh_cfg_path), render_client_json5(endpoint, "主机端 Zenoh Client（连接本地 Router）"))
        else:
            host_label, endpoint = resolve_host_endpoint(cfg, host_arg)
            if session_only:
                paths.tmp_dir.mkdir(parents=True, exist_ok=True)
                fd, tmp_json = tempfile.mkstemp(prefix="rmw_laptop_", suffix=".json5", dir=str(paths.tmp_dir))
                os.close(fd)
                zenoh_cfg_path = tmp_json
                atomic_write(Path(zenoh_cfg_path), render_client_json5(endpoint, f"临时从机端 Zenoh Client（{host_label}）"))
            else:
                atomic_write(Path(zenoh_cfg_path), render_client_json5(endpoint, f"从机端 Zenoh Client（连接 {host_label}）"))
                if host_label in cfg.get("hosts", {}):
                    cfg["active_host"] = host_label

    exports, unsets = compute_env_vars(
        mode,
        zenoh_config_path=zenoh_cfg_path if mode == "zenoh" else None,
        cyclonedds_uri=cyclonedds_uri,
        domain_id=domain_id,
        localhost_only=localhost_only,
        discovery_range=discovery_range,
        ros_distro=ros_distro,
    )

    header = f"# 由 {APP_NAME} 自动生成（{_dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}），模式：{mode}。"
    shell_text = render_shell_env(exports, unsets, header=header)

    if not session_only:
        cfg["mode"] = mode
        if domain_arg is not None:
            cfg["domain_id"] = domain_id
        if localhost_arg is not None:
            cfg["localhost_only"] = localhost_only
        if discovery_range_arg is not None:
            cfg["discovery_range"] = discovery_range
        if cyclonedds_uri_arg is not None:
            cfg["cyclonedds_uri"] = cyclonedds_uri
        save_config(paths, cfg)
        atomic_write(paths.env_file, shell_text)

    emit_shell(emit_path, shell_text)

    scope_tag = c_yellow("临时 · 仅当前终端") if session_only else c_green("全局 · 新终端 + 当前终端")
    lines = [
        f"{c_green('✓')} 已切换至 {mode_badge(mode)}  {c_text(MODE_TO_RMW[mode], True)}",
        f"  {pad_right(c_sub('生效范围'), 12)} {scope_tag}",
    ]
    if mode == "zenoh" and endpoint:
        lines.append(f"  {pad_right(c_sub('Zenoh 目标'), 12)} {c_text(endpoint)}  {c_dim(f'({host_label})')}")
        lines.append(f"  {pad_right(c_sub('配置文件'), 12)} {c_sub(zenoh_cfg_path)}")
    if mode == "cyclonedds":
        lines.append(f"  {pad_right(c_sub('XML 配置'), 12)} {c_sub(cyclonedds_uri or '未设置（默认）')}")
    lines.append(f"  {pad_right(c_sub('Domain ID'), 12)} {c_text(str(domain_id) if domain_id is not None else '默认 (0)')}")
    if ros_distro in ("jazzy", "kilted", "rolling"):
        lines.append(f"  {pad_right(c_sub('发现范围'), 12)} {c_text(exports.get('ROS_AUTOMATIC_DISCOVERY_RANGE', '默认'))} {c_dim(f'(ROS {ros_distro})')}")
    else:
        loc_val = exports.get("ROS_LOCALHOST_ONLY", "未设置")
        loc_desc = "（局域网互通）" if loc_val == "0" else ("（仅本机回环）" if loc_val == "1" else "")
        lines.append(f"  {pad_right(c_sub('Localhost'), 12)} {c_text(loc_val)} {c_dim(loc_desc)}")

    if not emit_path:
        lines.append("---")
        lines.append(f"{c_yellow('!')} 直接调用脚本不会修改当前终端，建议通过 shell 函数 {c_text('dds', True)} 使用")

    actions: List[str] = []
    if not session_only and role == "robot" and control_service and cfg.get("manage_service", True):
        ok, msg = manage_router_service(cfg.get("service_name", DEFAULT_SERVICE), should_run=(mode == "zenoh"))
        actions.append(f"  {c_green('✓') if ok else c_yellow('!')} {msg}")
    if stop_daemon:
        daemon_env = dict(os.environ)
        for k in unsets:
            daemon_env.pop(k, None)
        daemon_env.update(exports)
        ok, msg = stop_ros2_daemon(daemon_env)
        actions.append(f"  {c_green('✓') if ok else c_yellow('!')} {msg}")
    if actions:
        lines.append("---")
        lines.extend(actions)

    print(render_box(c_text("dds-switch 切换完成", True), lines))

    if run_check_after:
        print()
        run_check(paths, env_override=exports, unset_override=unsets)
    return 0


def cmd_status(paths: Paths) -> int:
    cfg = load_config(paths)
    saved = parse_env_file(paths.env_file)
    ros_distro = detect_ros_distro() or "未检测到"
    role = cfg.get("role", "laptop")

    saved_rmw = saved.get("RMW_IMPLEMENTATION") or "未配置"
    saved_mode = RMW_TO_MODE.get(saved_rmw, "unknown")
    curr_rmw = os.environ.get("RMW_IMPLEMENTATION") or "未设置（默认）"
    curr_mode = RMW_TO_MODE.get(os.environ.get("RMW_IMPLEMENTATION", ""), "unknown")
    curr_domain = os.environ.get("ROS_DOMAIN_ID") or "默认 (0)"
    curr_local = os.environ.get("ROS_LOCALHOST_ONLY")
    curr_range = os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE")

    lines = [
        f"{pad_right(c_sub('节点类型'), 14)} {c_teal(role_label(role))}",
        f"{pad_right(c_sub('ROS 2 版本'), 14)} {c_text(ros_distro)}",
        "---",
        f"{pad_right(c_sub('全局默认'), 14)} {mode_badge(saved_mode)}  {c_text(saved_rmw)}",
        f"{pad_right(c_sub('当前终端'), 14)} {mode_badge(curr_mode)}  {c_text(curr_rmw)}",
    ]
    if os.environ.get("ZENOH_SESSION_CONFIG_URI"):
        lines.append(f"{pad_right(c_sub('Zenoh 配置'), 14)} {c_sub(os.environ['ZENOH_SESSION_CONFIG_URI'])}")
    if os.environ.get("CYCLONEDDS_URI"):
        lines.append(f"{pad_right(c_sub('Cyclone 配置'), 14)} {c_sub(os.environ['CYCLONEDDS_URI'])}")
    lines.append(f"{pad_right(c_sub('Domain ID'), 14)} {c_text(curr_domain)}")
    if curr_range is not None:
        lines.append(f"{pad_right(c_sub('发现范围'), 14)} {c_text(curr_range)}")
    else:
        loc_desc = "（局域网互通）" if curr_local == "0" else ("（仅本机回环）" if curr_local == "1" else "")
        lines.append(f"{pad_right(c_sub('Localhost'), 14)} {c_text(curr_local if curr_local is not None else '未设置')} {c_dim(loc_desc)}")

    if saved_rmw != "未配置" and saved_rmw != os.environ.get("RMW_IMPLEMENTATION"):
        lines.append(f"{c_yellow('!')} 当前终端与全局默认不同（可能为临时切换，或未重新 source）")

    lines.append("---")
    hosts = cfg.get("hosts", {})
    name_w = max((disp_width(k) for k in hosts), default=7)
    lines.append(c_sub("小车 IP 预设："))
    for name, ep in hosts.items():
        mark = c_green("●") if name == cfg.get("active_host") else c_dim("○")
        tag = c_dim(" (默认)") if name == cfg.get("active_host") else ""
        lines.append(f"  {mark} {pad_right(c_text(name), name_w + 1)} {c_sub('→')} {c_text(ep)}{tag}")

    if role == "robot":
        svc = cfg.get("service_name", DEFAULT_SERVICE)
        if service_exists(svc):
            act, en = query_service_state(svc)
            dot = c_green("●") if act == "active" else c_red("●")
            lines.append("---")
            lines.append(f"{pad_right(c_sub('Router 服务'), 14)} {dot} {c_text(svc)} {c_dim(f'(active={act}, enabled={en})')}")
        else:
            lines.append("---")
            lines.append(f"{pad_right(c_sub('Router 服务'), 14)} {c_yellow('!')} {svc}（未安装）")

    print(render_box(c_mauve("dds-switch 状态", True), lines))
    return 0


def run_check(
    paths: Paths,
    *,
    run_doctor: bool = False,
    env_override: Optional[Dict[str, str]] = None,
    unset_override: Optional[List[str]] = None,
) -> int:
    cfg = load_config(paths)
    role = cfg.get("role", "laptop")
    env = dict(os.environ)
    if unset_override:
        for k in unset_override:
            env.pop(k, None)
    if env_override:
        env.update(env_override)

    saved = parse_env_file(paths.env_file)
    rmw = env.get("RMW_IMPLEMENTATION") or saved.get("RMW_IMPLEMENTATION") or "rmw_fastrtps_cpp"
    mode = RMW_TO_MODE.get(rmw, "unknown")
    ros_distro = detect_ros_distro(env)
    issues = 0
    lines: List[str] = [
        f"{c_sub('节点')} {c_teal(role_label(role))}   {mode_badge(mode)}  {c_text(rmw)}",
        "---",
    ]

    if ros_distro:
        lines.append(f"{c_green('✓')} ROS 2 发行版：{c_text(ros_distro)}")
        if ros_distro != "humble":
            lines.append(f"{c_yellow('!')} 提示：与 Humble 主机直连通信（尤其 Zenoh）建议两端保持同一发行版")
    else:
        lines.append(f"{c_yellow('!')} 未检测到 ROS_DISTRO（请确认已 source /opt/ros/<distro>/setup.bash）")

    if env_override is None and saved.get("RMW_IMPLEMENTATION") and saved.get("RMW_IMPLEMENTATION") != os.environ.get("RMW_IMPLEMENTATION"):
        lines.append(f"{c_yellow('!')} 当前终端与全局默认 RMW 不一致（{os.environ.get('RMW_IMPLEMENTATION') or '未设置'} vs {saved['RMW_IMPLEMENTATION']}）")

    if rmw != "rmw_zenoh_cpp" and env.get("ZENOH_SESSION_CONFIG_URI"):
        lines.append(f"{c_red('✗')} 非 Zenoh 模式仍残留 ZENOH_SESSION_CONFIG_URI={env['ZENOH_SESSION_CONFIG_URI']}")
        issues += 1

    if shutil.which("ros2") is not None:
        probe_env = dict(env)
        probe_env["RMW_IMPLEMENTATION"] = rmw
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import os; from rclpy.utilities import get_rmw_implementation_identifier as f; "
                    "actual = f(); assert actual == os.environ['RMW_IMPLEMENTATION'], f'{actual} != {os.environ[\"RMW_IMPLEMENTATION\"]}'",
                ],
                env=probe_env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0:
                lines.append(f"{c_green('✓')} RMW 库加载正常：{c_text(rmw)}")
            else:
                msg = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["未知错误"]
                lines.append(f"{c_red('✗')} RMW 库加载失败 ({rmw})：{msg[0]}")
                issues += 1
        except Exception as exc:
            lines.append(f"{c_yellow('!')} 跳过 RMW 加载检查：{exc}")
    else:
        lines.append(f"{c_dim('•')} 未检测到 ros2 命令，跳过 rclpy 加载检查")

    if rmw == "rmw_zenoh_cpp":
        zenoh_cfg = Path(env.get("ZENOH_SESSION_CONFIG_URI") or cfg["zenoh_client_config"]).expanduser()
        if zenoh_cfg.exists():
            eps = parse_json5_endpoints(zenoh_cfg)
            lines.append(f"{c_green('✓')} Zenoh 配置可读：{c_sub(str(zenoh_cfg))} {c_dim('→')} {c_text(str(eps))}")
            for ep in eps:
                try:
                    host, port = parse_endpoint_host_port(ep)
                except ValueError as exc:
                    lines.append(f"{c_red('✗')} 无效 endpoint {ep}：{exc}")
                    issues += 1
                    continue
                ok, msg = tcp_check(host, port, timeout=2.0)
                lines.append(f"{c_green('✓') if ok else c_red('✗')} {msg}")
                if not ok:
                    issues += 1
        else:
            lines.append(f"{c_red('✗')} 找不到 Zenoh 配置文件：{zenoh_cfg}")
            issues += 1

        if role == "robot":
            zenohd_bin = shutil.which("zenohd")
            if zenohd_bin:
                lines.append(f"{c_green('✓')} zenohd 已安装：{c_sub(zenohd_bin)}")
            else:
                lines.append(f"{c_red('✗')} 未找到 zenohd（下载地址：{ZENOH_ECLIPSE_MIRROR_172}）")
                issues += 1
            svc = cfg.get("service_name", DEFAULT_SERVICE)
            if service_exists(svc):
                act, en = query_service_state(svc)
                ok = act == "active"
                lines.append(f"{c_green('✓') if ok else c_red('✗')} {svc}：active={act}, enabled={en}")
                if not ok:
                    issues += 1
            else:
                lines.append(f"{c_yellow('!')} 未安装 {svc}")

    elif rmw == "rmw_cyclonedds_cpp":
        uri = env.get("CYCLONEDDS_URI")
        if not uri:
            lines.append(f"{c_yellow('!')} 未设置 CYCLONEDDS_URI（使用 CycloneDDS 默认配置）")
        elif uri.startswith("file://"):
            xml_path = Path(uri[len("file://"):])
            if xml_path.exists():
                lines.append(f"{c_green('✓')} CycloneDDS 配置可读：{c_sub(str(xml_path))}")
            else:
                lines.append(f"{c_red('✗')} 找不到 CycloneDDS 配置：{xml_path}")
                issues += 1
        else:
            lines.append(f"{c_green('✓')} CYCLONEDDS_URI 已设置")

    if run_doctor and shutil.which("ros2") is not None:
        try:
            proc = subprocess.run(["ros2", "doctor", "--report"], env=env, capture_output=True, text=True, timeout=15)
            for ln in proc.stdout.splitlines():
                if "middleware name" in ln.lower():
                    val = ln.split(":", 1)[-1].strip()
                    lines.append(f"{c_blue('•')} ros2 doctor middleware：{c_text(val, True)}")
                    break
        except Exception as exc:
            lines.append(f"{c_yellow('!')} ros2 doctor 执行失败：{exc}")

    title = c_green("健康检查通过", True) if issues == 0 else c_red(f"健康检查发现 {issues} 个问题", True)
    print(render_box(title, lines))
    return 0 if issues == 0 else 1


def migrate_bashrc(paths: Paths) -> Tuple[bool, str]:
    shell_ref = str(paths.shell_script)
    block = (
        f"{MANAGED_START}\n"
        f'if [ -r "{shell_ref}" ]; then\n'
        f'    source "{shell_ref}"\n'
        "fi\n"
        f"{MANAGED_END}\n"
    )

    if paths.bashrc.exists():
        original = paths.bashrc.read_text(encoding="utf-8")
        backup = paths.config_dir / f"bashrc.backup.{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        atomic_write(backup, original)
        lines = original.splitlines()
    else:
        backup = None
        lines = []

    block_starts = {s for s, _ in LEGACY_BLOCKS} | {MANAGED_START}
    block_ends = {e for _, e in LEGACY_BLOCKS} | {MANAGED_END}

    out: List[str] = []
    skip_block = False
    need_local_bin_path = False

    for line in lines:
        stripped = line.strip()
        if stripped in block_starts:
            skip_block = True
            continue
        if stripped in block_ends and skip_block:
            skip_block = False
            continue
        if skip_block:
            if ".local/bin" in line:
                need_local_bin_path = True
            continue
        if MIGRATE_RE.match(line):
            out.append(f"# [migrated to dds-switch] {line}")
            continue
        out.append(line)

    while out and out[-1] == "":
        out.pop()
    if out:
        out.append("")
    if need_local_bin_path:
        out.append('case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac')
        out.append("")
    out.append(block.rstrip("\n"))
    out.append("")

    atomic_write(paths.bashrc, "\n".join(out))
    if backup:
        return True, f"已更新 {paths.bashrc}（备份：{backup.name}）"
    return True, f"已创建 {paths.bashrc} 并写入受管加载块"


def render_systemd_service(zenohd_bin: str, router_cfg: Path, user: str, group: str) -> str:
    return (
        "[Unit]\n"
        "Description=Zenoh Router Service\n"
        "After=network.target network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={zenohd_bin} -c {router_cfg}\n"
        "Restart=always\n"
        "RestartSec=3\n"
        f"User={user}\n"
        f"Group={group}\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def install_systemd_service(paths: Paths, cfg: Dict[str, Any]) -> Tuple[bool, str]:
    zenohd_bin = shutil.which("zenohd") or ("/usr/local/bin/zenohd" if Path("/usr/local/bin/zenohd").exists() else "")
    if not zenohd_bin:
        return False, "未找到 zenohd 二进制（请先安装到 /usr/local/bin/zenohd）"

    import grp
    import pwd

    user = pwd.getpwuid(os.getuid()).pw_name
    group = grp.getgrgid(os.getgid()).gr_name
    service_name = cfg.get("service_name", DEFAULT_SERVICE)
    unit_text = render_systemd_service(zenohd_bin, Path(cfg["zenoh_router_config"]), user, group)
    target = Path("/etc/systemd/system") / service_name

    paths.tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_unit = paths.tmp_dir / service_name
    atomic_write(tmp_unit, unit_text)

    if os.geteuid() == 0:
        shutil.copy2(tmp_unit, target)
        cmds = [["systemctl", "daemon-reload"], ["systemctl", "enable", "--now", service_name]]
    else:
        sudo_prefix = ["sudo"] if sys.stdin.isatty() else ["sudo", "-n"]
        proc = subprocess.run([*sudo_prefix, "install", "-m", "644", str(tmp_unit), str(target)])
        if proc.returncode != 0:
            return False, (
                f"无权写入 {target}，可手动执行：\n"
                f"  sudo install -m 644 {tmp_unit} {target}\n"
                f"  sudo systemctl daemon-reload && sudo systemctl enable --now {service_name}"
            )
        cmds = [[*sudo_prefix, "systemctl", "daemon-reload"], [*sudo_prefix, "systemctl", "enable", "--now", service_name]]

    for cmd in cmds:
        if subprocess.run(cmd).returncode != 0:
            return False, f"执行失败：{' '.join(cmd)}"
    return True, f"已安装并启用 {service_name}"


def cmd_init(paths: Paths, args: argparse.Namespace) -> int:
    existing = paths.config_file.exists()
    if existing:
        cfg = load_config(paths)
        role = args.role or cfg.get("role") or prompt_role()
    else:
        role = args.role or prompt_role()
        cfg = default_config(paths, role=role)
    if args.role:
        cfg["role"] = args.role
        cfg["manage_service"] = (args.role == "robot")
        client_name = "rmw_robot.json5" if args.role == "robot" else "rmw_laptop.json5"
        cfg["zenoh_client_config"] = str(paths.zenoh_dir / client_name)

    role = cfg["role"]
    if args.host_ip:
        ep = normalize_endpoint(args.host_ip)
        cfg.setdefault("hosts", {})["default"] = ep
        cfg["active_host"] = "default"
    if args.listen_port:
        port = _validate_port(str(args.listen_port))
        cfg["zenoh_listen"] = f"tcp/0.0.0.0:{port}"

    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.zenoh_dir.mkdir(parents=True, exist_ok=True)
    lines: List[str] = [f"{c_sub('节点类型')} {c_teal(role_label(role))}", "---"]

    if role == "robot":
        router_cfg = Path(cfg["zenoh_router_config"])
        listen_ep = normalize_endpoint(cfg.get("zenoh_listen", DEFAULT_LISTEN))
        _, listen_port = parse_endpoint_host_port(listen_ep)
        if not router_cfg.exists() or args.overwrite_zenoh:
            atomic_write(router_cfg, render_router_json5(listen_ep))
            lines.append(f"{c_green('✓')} 已生成 {c_sub(str(router_cfg))}")
        else:
            lines.append(f"{c_dim('•')} 保留现有 {c_sub(str(router_cfg))}")
        client_cfg = Path(cfg["zenoh_client_config"])
        if not client_cfg.exists() or args.overwrite_zenoh:
            atomic_write(client_cfg, render_client_json5(f"tcp/127.0.0.1:{listen_port}", "主机端 Zenoh Client（连接本地 Router）"))
            lines.append(f"{c_green('✓')} 已生成 {c_sub(str(client_cfg))}")
        else:
            lines.append(f"{c_dim('•')} 保留现有 {c_sub(str(client_cfg))}")
    else:
        client_cfg = Path(cfg["zenoh_client_config"])
        _, ep = resolve_host_endpoint(cfg, None)
        if not client_cfg.exists() or args.overwrite_zenoh:
            atomic_write(client_cfg, render_client_json5(ep, "从机端 Zenoh Client"))
            lines.append(f"{c_green('✓')} 已生成 {c_sub(str(client_cfg))}")
        else:
            lines.append(f"{c_dim('•')} 保留现有 {c_sub(str(client_cfg))}")

    save_config(paths, cfg)
    lines.append(f"{c_green('✓')} 已保存配置 {c_sub(str(paths.config_file))}")

    if not paths.env_file.exists():
        initial_mode = cfg.get("mode", "fastdds")
        for legacy_env in (
            paths.home / ".config" / "ros2-rmw-switch" / "env.bash",
        ):
            if legacy_env.exists():
                old_vals = parse_env_file(legacy_env)
                if old_vals.get("RMW_IMPLEMENTATION") in RMW_TO_MODE:
                    initial_mode = RMW_TO_MODE[old_vals["RMW_IMPLEMENTATION"]]
                    break
        else:
            if os.environ.get("RMW_IMPLEMENTATION") in RMW_TO_MODE:
                initial_mode = RMW_TO_MODE[os.environ["RMW_IMPLEMENTATION"]]
        exports, unsets = compute_env_vars(
            initial_mode,
            zenoh_config_path=cfg["zenoh_client_config"] if initial_mode == "zenoh" else None,
            cyclonedds_uri=cfg.get("cyclonedds_uri"),
            domain_id=cfg.get("domain_id"),
            localhost_only=cfg.get("localhost_only", 0),
            discovery_range=cfg.get("discovery_range"),
            ros_distro=detect_ros_distro(),
        )
        cfg["mode"] = initial_mode
        save_config(paths, cfg)
        atomic_write(paths.env_file, render_shell_env(exports, unsets, header=f"# 由 {APP_NAME} 初始化生成（模式：{initial_mode}）"))
        lines.append(f"{c_green('✓')} 已初始化 {c_sub(str(paths.env_file))} {c_dim(f'(mode={initial_mode})')}")
    else:
        lines.append(f"{c_dim('•')} 保留现有 {c_sub(str(paths.env_file))}")

    if not args.no_bashrc:
        ok, msg = migrate_bashrc(paths)
        lines.append(f"{c_green('✓') if ok else c_red('✗')} {msg}")

    if role == "robot" and args.install_service:
        ok, msg = install_systemd_service(paths, cfg)
        lines.append(f"{c_green('✓') if ok else c_yellow('!')} {msg}")

    lines.append("---")
    lines.append(f"执行 {c_teal('source ~/.bashrc')}（或新开终端）后输入 {c_text('dds', True)} 开始使用")
    print(render_box(c_green("dds-switch 初始化完成", True), lines))
    return 0


def cmd_host(paths: Paths, args: argparse.Namespace) -> int:
    cfg = load_config(paths)
    hosts: Dict[str, str] = cfg.setdefault("hosts", {})
    sub = args.host_cmd

    if sub == "list":
        name_w = max((disp_width(k) for k in hosts), default=7)
        lines: List[str] = []
        for name, ep in hosts.items():
            active = name == cfg.get("active_host")
            mark = c_green("●") if active else c_dim("○")
            tag = c_green(" [默认]") if active else ""
            lines.append(f"{mark} {pad_right(c_text(name, active), name_w + 2)} {c_sub('→')}  {c_text(ep)}{tag}")
        print(render_box(c_blue("小车 IP 预设列表", True), lines, min_width=46))
        return 0

    if sub == "add":
        name = args.name.strip()
        if not re.match(r"^[A-Za-z0-9_.-]+$", name):
            raise ValueError(f"预设名只能包含字母、数字、下划线、点或连字符：{name!r}")
        ep = normalize_endpoint(args.endpoint)
        hosts[name] = ep
        save_config(paths, cfg)
        print(f"{c_green('✓')} 已保存预设 {c_text(name, True)} {c_sub('→')} {c_teal(ep)}")
        return 0

    if sub == "rm":
        name = args.name.strip()
        if name not in hosts:
            raise ValueError(f"找不到预设：{name}")
        if len(hosts) == 1:
            raise ValueError("至少需要保留一个小车预设")
        del hosts[name]
        if cfg.get("active_host") == name:
            cfg["active_host"] = next(iter(hosts.keys()))
        save_config(paths, cfg)
        print(f"{c_green('✓')} 已删除预设 {c_text(name, True)}")
        return 0

    if sub == "use":
        name = args.name.strip()
        if name not in hosts:
            raise ValueError(f"找不到预设：{name}")
        cfg["active_host"] = name
        save_config(paths, cfg)
        print(f"{c_green('✓')} 已设为默认小车预设：{c_text(name, True)} {c_sub('→')} {c_teal(hosts[name])}")
        if cfg.get("role") != "robot":
            client_cfg = Path(cfg["zenoh_client_config"])
            if cfg.get("mode") == "zenoh" or client_cfg.exists():
                atomic_write(client_cfg, render_client_json5(hosts[name], f"从机端 Zenoh Client（连接 {name}）"))
                print(f"  {c_green('✓')} 已更新 {c_sub(str(client_cfg))}")
        return 0

    raise ValueError(f"未知 host 子命令：{sub}")


def list_clean_targets(paths: Paths) -> Tuple[List[Path], List[Path], List[Path]]:
    backups = sorted(
        paths.config_dir.glob("bashrc.backup.*"),
        key=lambda p: p.stat().st_mtime if p.exists() else 0,
        reverse=True,
    )
    tmps = sorted(paths.tmp_dir.glob("*")) if paths.tmp_dir.exists() else []
    legacy: List[Path] = []
    for cand in (paths.home / ".config" / "ros2-rmw-switch", paths.home / ".local" / "bin" / "ros2-rmw"):
        if cand.exists():
            legacy.append(cand)
    return backups, tmps, legacy


def _remove_path(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    elif p.exists() or p.is_symlink():
        p.unlink()


def cmd_clean(paths: Paths, args: argparse.Namespace) -> int:
    backups, tmps, legacy = list_clean_targets(paths)
    if not backups and not tmps and not legacy:
        print(render_box(c_green("清理检查", True), [f"{c_green('✓')} 当前没有需要清理的备份或临时文件"]))
        return 0

    lines: List[str] = []
    total_backup_bytes = sum(p.stat().st_size for p in backups if p.exists())
    total_tmp_bytes = sum(p.stat().st_size for p in tmps if p.is_file())
    lines.append(f"{pad_right(c_sub('.bashrc 备份'), 16)} {c_text(str(len(backups)))} 个  {c_dim(f'({human_size(total_backup_bytes)})')}")
    for b in backups[:5]:
        mtime = _dt.datetime.fromtimestamp(b.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"  {c_dim('•')} {b.name}  {c_dim(f'{mtime} · {human_size(b.stat().st_size)}')}")
    if len(backups) > 5:
        lines.append(f"  {c_dim(f'… 还有 {len(backups) - 5} 份较早备份')}")
    lines.append(f"{pad_right(c_sub('临时配置文件'), 16)} {c_text(str(len(tmps)))} 个  {c_dim(f'({human_size(total_tmp_bytes)})')}")
    if legacy:
        lines.append("---")
        lines.append(f"{c_yellow('!')} 检测到旧版 ros2-rmw 残留：")
        for lp in legacy:
            lines.append(f"  {c_dim('•')} {c_sub(str(lp))}")
    print(render_box(c_yellow("清理备份与临时文件", True), lines))

    to_delete_backups: List[Path] = []
    to_delete_tmps: List[Path] = []
    to_delete_legacy: List[Path] = []

    if args.all:
        to_delete_backups = backups
        to_delete_tmps = tmps
    elif args.keep is not None:
        if args.keep < 0:
            raise ValueError("--keep 不能为负数")
        to_delete_backups = backups[args.keep:]
        to_delete_tmps = tmps
    elif sys.stdin.isatty() and not args.yes:
        print(f"  {c_sub('[1]')} 清理全部备份与临时文件")
        print(f"  {c_sub('[2]')} 仅保留最近 N 份备份（并清理临时文件）")
        if legacy:
            print(f"  {c_sub('[3]')} 清理全部备份 + 临时文件 + 旧版 ros2-rmw 残留")
        print(f"  {c_sub('[0]')} 取消")
        choice = _prompt("请选择", "0")
        if choice == "0":
            print(c_dim("  已取消清理。"))
            return 0
        if choice == "1":
            to_delete_backups, to_delete_tmps = backups, tmps
        elif choice == "2":
            keep_raw = _prompt("保留最近几份备份", "1")
            try:
                keep_n = max(0, int(keep_raw))
            except ValueError as exc:
                raise ValueError("请输入非负整数") from exc
            to_delete_backups = backups[keep_n:]
            to_delete_tmps = tmps
        elif choice == "3" and legacy:
            to_delete_backups, to_delete_tmps, to_delete_legacy = backups, tmps, legacy
        else:
            print(c_red("  无效选项，已取消。"))
            return 1
    else:
        print(c_yellow("提示：非交互模式请指定 --all 或 --keep N（可配合 --yes）。"))
        return 0

    if args.include_legacy:
        to_delete_legacy = legacy

    targets = [*to_delete_backups, *to_delete_tmps, *to_delete_legacy]
    if not targets:
        print(f"{c_green('✓')} 无需删除任何文件（已满足保留条件）。")
        return 0

    if not args.yes and sys.stdin.isatty() and (args.all or args.keep is not None):
        ans = _prompt(f"确认删除以上 {len(targets)} 项？ [y/N]", "n").lower()
        if ans not in ("y", "yes"):
            print(c_dim("  已取消清理。"))
            return 0

    removed = 0
    for p in targets:
        try:
            _remove_path(p)
            removed += 1
        except OSError as exc:
            print(c_red(f"✗ 删除失败 {p}：{exc}"), file=sys.stderr)
    print(f"{c_green('✓')} 已清理 {c_text(str(removed), True)} 项文件/目录。")
    return 0


def _prompt(label: str, default: Optional[str] = None) -> str:
    suffix = c_dim(f" [{default}]") if default is not None else ""
    try:
        val = input(f"  {c_text(label)}{suffix} {c_green('›')} ").strip()
    except EOFError:
        return ""
    return val if val else (default or "")


def _interactive_choose_host(cfg: Dict[str, Any]) -> Optional[str]:
    hosts = list(cfg.get("hosts", {}).items())
    lines: List[str] = []
    for i, (name, ep) in enumerate(hosts, 1):
        active = name == cfg.get("active_host")
        mark = c_green("●") if active else c_dim("○")
        lines.append(f"{c_sub(f'[{i}]')} {mark} {c_text(name, active)}  {c_sub('→')}  {c_teal(ep)}")
    lines.append(f"{c_sub('[c]')} 手动输入临时 IP / 端口")
    lines.append(f"{c_sub('[0]')} 返回上级菜单")
    print(render_box(c_blue("选择目标小车 IP 预设", True), lines, min_width=46))
    ans = _prompt("请选择", "1")
    if ans == "0":
        return None
    if ans.lower() == "c":
        raw = _prompt("输入 IP 或 IP:端口", "192.168.1.102:7447")
        return raw if raw else None
    try:
        idx = int(ans) - 1
        if 0 <= idx < len(hosts):
            return hosts[idx][0]
    except ValueError:
        pass
    print(c_red("  无效选项"))
    return None


def cmd_interactive(paths: Paths, emit_path: Optional[str] = None) -> int:
    while True:
        cfg = load_config(paths)
        saved = parse_env_file(paths.env_file)
        saved_rmw = saved.get("RMW_IMPLEMENTATION") or "未配置"
        saved_mode = RMW_TO_MODE.get(saved_rmw, "unknown")
        curr_rmw = os.environ.get("RMW_IMPLEMENTATION") or "未设置"
        curr_mode = RMW_TO_MODE.get(curr_rmw, "unknown")
        role = cfg.get("role", "laptop")
        ros_distro = detect_ros_distro() or "未知"
        active_host = cfg.get("active_host", "default")
        active_ep = cfg["hosts"][active_host]

        lines = [
            f"{c_sub('节点')} {c_teal(role_label(role))}   {c_sub('ROS')} {c_text(ros_distro)}",
            f"{c_sub('全局')} {mode_badge(saved_mode)}  {c_sub('当前')} {mode_badge(curr_mode)}",
            f"{c_sub('Domain ID')} {c_text(str(cfg.get('domain_id')) if cfg.get('domain_id') is not None else '默认(0)')}   {c_sub('小车')} {c_text(active_host)} {c_dim(f'({active_ep})')}",
            "---",
            f"{c_mauve('[1]', True)}  切换到 Zenoh          {c_dim('rmw_zenoh_cpp · WiFi/跨网段首选')}",
            f"{c_blue('[2]', True)}  切换到 FastDDS        {c_dim('rmw_fastrtps_cpp · ROS 2 默认')}",
            f"{c_teal('[3]', True)}  切换到 CycloneDDS     {c_dim('rmw_cyclonedds_cpp · 自定义 XML')}",
            f"{c_yellow('[4]', True)}  临时切换              {c_dim('仅当前终端生效，不改全局')}",
            f"{c_sub('[5]')}  管理小车 IP 预设      {c_dim('add / list / use / rm')}",
            f"{c_sub('[6]')}  网络参数设置          {c_dim('DOMAIN_ID / Localhost / XML')}",
            f"{c_sub('[7]')}  运行健康检查          {c_dim('check --doctor')}",
            f"{c_sub('[8]')}  查看详细状态          {c_dim('status')}",
            f"{c_sub('[9]')}  初始化配置 / 修复环境 {c_dim('init')}",
            f"{c_sub('[10]')} 清理备份与临时文件    {c_dim('clean')}",
            f"{c_dim('[0]')}  {c_dim('退出')}",
        ]
        print()
        print(render_box(c_mauve("dds-switch", True) + c_dim(" · ROS 2 RMW 切换工具"), lines, min_width=58))

        choice = _prompt("请选择 [0-10]")
        print()
        if choice in ("0", "q", "exit"):
            return 0
        try:
            if choice == "1":
                host_arg = None
                if role != "robot":
                    host_arg = _interactive_choose_host(cfg)
                    if host_arg is None:
                        continue
                apply_switch(paths, "zenoh", host_arg=host_arg, run_check_after=True, emit_path=emit_path)
                return 0
            elif choice == "2":
                apply_switch(paths, "fastdds", run_check_after=True, emit_path=emit_path)
                return 0
            elif choice == "3":
                apply_switch(paths, "cyclonedds", run_check_after=True, emit_path=emit_path)
                return 0
            elif choice == "4":
                mode_raw = _prompt("临时模式 [1=zenoh, 2=fastdds, 3=cyclonedds]", "2")
                mode = {"1": "zenoh", "2": "fastdds", "3": "cyclonedds"}.get(mode_raw, mode_raw)
                host_arg = None
                if normalize_mode(mode) == "zenoh" and role != "robot":
                    host_arg = _interactive_choose_host(cfg)
                    if host_arg is None:
                        continue
                dom = _prompt("ROS_DOMAIN_ID（回车保持当前）", "")
                apply_switch(
                    paths,
                    mode,
                    host_arg=host_arg,
                    domain_arg=dom if dom else None,
                    session_only=True,
                    stop_daemon=True,
                    control_service=False,
                    run_check_after=True,
                    emit_path=emit_path,
                )
                return 0
            elif choice == "5":
                print(f"  {c_sub('[1]')} 查看  {c_sub('[2]')} 新增/修改  {c_sub('[3]')} 设为默认  {c_sub('[4]')} 删除")
                sub = _prompt("请选择", "1")
                if sub == "1":
                    cmd_host(paths, argparse.Namespace(host_cmd="list"))
                elif sub == "2":
                    name = _prompt("预设名称（如 custA）")
                    ep = _prompt("小车 IP 或 IP:端口", "192.168.1.102:7447")
                    if name and ep:
                        cmd_host(paths, argparse.Namespace(host_cmd="add", name=name, endpoint=ep))
                elif sub == "3":
                    name = _prompt("要设为默认的预设名称")
                    if name:
                        cmd_host(paths, argparse.Namespace(host_cmd="use", name=name))
                elif sub == "4":
                    name = _prompt("要删除的预设名称")
                    if name:
                        cmd_host(paths, argparse.Namespace(host_cmd="rm", name=name))
            elif choice == "6":
                dom = _prompt("ROS_DOMAIN_ID (0-232 或 default)", str(cfg.get("domain_id") if cfg.get("domain_id") is not None else "default"))
                loc = _prompt("ROS_LOCALHOST_ONLY (0=局域网互通, 1=仅本机)", str(cfg.get("localhost_only", 0)))
                cyc = _prompt("CYCLONEDDS_URI（文件路径或 none）", cfg.get("cyclonedds_uri") or "none")
                cfg["domain_id"] = validate_domain_id(dom)
                if loc in ("0", "1"):
                    cfg["localhost_only"] = int(loc)
                cfg["cyclonedds_uri"] = normalize_cyclonedds_uri(cyc)
                save_config(paths, cfg)
                print(f"{c_green('✓')} 已保存网络参数，正在同步到当前全局模式…")
                apply_switch(paths, cfg.get("mode", "fastdds"), stop_daemon=True, control_service=False, check_install=False, emit_path=emit_path)
            elif choice == "7":
                run_check(paths, run_doctor=True)
            elif choice == "8":
                cmd_status(paths)
            elif choice == "9":
                ns = argparse.Namespace(
                    role=role,
                    host_ip=None,
                    listen_port=None,
                    overwrite_zenoh=False,
                    no_bashrc=False,
                    install_service=(role == "robot" and _prompt("是否安装/重装 zenoh-router.service? [y/N]", "n").lower() == "y"),
                )
                cmd_init(paths, ns)
            elif choice == "10":
                cmd_clean(paths, argparse.Namespace(all=False, keep=None, include_legacy=False, yes=False))
            else:
                print(c_red("  无效选项，请输入 0 到 10。"))
        except Exception as exc:
            print(c_red(f"  ✗ 错误：{exc}"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dds",
        description="ROS 2 DDS / Zenoh 配置切换工具（小车主机 / 笔记本从机）",
    )
    parser.add_argument("--emit-shell", help=argparse.SUPPRESS)
    parser.add_argument("--shell-script", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="cmd")

    def add_switch_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("mode", help="目标模式：zenoh | fastdds | cyclonedds")
        p.add_argument("--host", help="小车预设名或 IP[:PORT]（从机 Zenoh 模式）")
        p.add_argument("--domain", help="ROS_DOMAIN_ID（0-232 或 default）")
        p.add_argument("--localhost", type=int, choices=[0, 1], help="ROS_LOCALHOST_ONLY（0=局域网, 1=仅本机；Jazzy 自动映射）")
        p.add_argument("--discovery-range", choices=VALID_DISCOVERY_RANGES, help="Jazzy+ ROS_AUTOMATIC_DISCOVERY_RANGE")
        p.add_argument("--cyclonedds-uri", help="CYCLONEDDS_URI 文件路径或 none")
        p.add_argument("--no-daemon-stop", action="store_true", help="跳过 ros2 daemon stop")
        p.add_argument("--no-service", action="store_true", help="主机端跳过 zenoh-router.service 启停")
        p.add_argument("--skip-install-prompt", action="store_true", help="缺失 RMW 时不交互询问安装")
        p.add_argument("--check", action="store_true", help="切换后自动执行健康检查")

    p_use = sub.add_parser("use", help="切换模式（默认全局生效并立即应用到当前终端）")
    add_switch_flags(p_use)
    p_use.add_argument("--session", action="store_true", help="仅在当前终端临时生效，不修改全局配置")

    p_temp = sub.add_parser("temp", help="仅在当前终端临时切换（等价于 use --session）")
    add_switch_flags(p_temp)

    sub.add_parser("status", help="查看当前终端与全局默认配置状态")

    p_check = sub.add_parser("check", help="执行环境、配置与连通性健康检查")
    p_check.add_argument("--doctor", action="store_true", help="同时运行 ros2 doctor --report")

    p_host = sub.add_parser("host", help="管理小车 Zenoh IP 预设")
    host_sub = p_host.add_subparsers(dest="host_cmd", required=True)
    host_sub.add_parser("list", help="列出所有小车预设")
    p_h_add = host_sub.add_parser("add", help="新增或更新小车预设")
    p_h_add.add_argument("name", help="预设名（如 custA）")
    p_h_add.add_argument("endpoint", help="IP、IP:PORT 或 tcp/IP:PORT")
    p_h_rm = host_sub.add_parser("rm", help="删除小车预设")
    p_h_rm.add_argument("name", help="预设名")
    p_h_use = host_sub.add_parser("use", help="切换默认小车预设")
    p_h_use.add_argument("name", help="预设名")

    p_init = sub.add_parser("init", help="初始化配置 / 修复 .bashrc")
    p_init.add_argument("--role", choices=["laptop", "robot"], help="节点类型：robot（小车主机）或 laptop（笔记本从机）；首次初始化必填")
    p_init.add_argument("--host-ip", help="初始化默认小车 IP[:PORT]（从机端）")
    p_init.add_argument("--listen-port", type=int, help="Router 监听端口（主机端，默认 7447）")
    p_init.add_argument("--overwrite-zenoh", action="store_true", help="覆盖已有的 ~/.config/zenoh/*.json5")
    p_init.add_argument("--no-bashrc", action="store_true", help="不修改 ~/.bashrc")
    p_init.add_argument("--install-service", action="store_true", help="在主机端安装并启用 zenoh-router.service")

    p_clean = sub.add_parser("clean", help="清理 .bashrc 备份与临时文件")
    p_clean.add_argument("--all", action="store_true", help="删除全部备份与临时文件")
    p_clean.add_argument("--keep", type=int, help="保留最近 N 份备份，删除其余备份与临时文件")
    p_clean.add_argument("--include-legacy", action="store_true", help="同时删除旧版 ros2-rmw 残留文件")
    p_clean.add_argument("-y", "--yes", action="store_true", help="跳过删除确认")

    sub.add_parser("menu", help="打开终端交互菜单")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    paths = Paths.from_env(shell_script_override=args.shell_script)

    try:
        if args.cmd in (None, "menu"):
            return cmd_interactive(paths, emit_path=args.emit_shell)
        if args.cmd == "use":
            return apply_switch(
                paths,
                args.mode,
                host_arg=args.host,
                domain_arg=args.domain,
                localhost_arg=args.localhost,
                discovery_range_arg=args.discovery_range,
                cyclonedds_uri_arg=args.cyclonedds_uri,
                session_only=args.session,
                stop_daemon=not args.no_daemon_stop,
                control_service=not args.no_service,
                run_check_after=args.check,
                skip_install_prompt=args.skip_install_prompt,
                emit_path=args.emit_shell,
            )
        if args.cmd == "temp":
            return apply_switch(
                paths,
                args.mode,
                host_arg=args.host,
                domain_arg=args.domain,
                localhost_arg=args.localhost,
                discovery_range_arg=args.discovery_range,
                cyclonedds_uri_arg=args.cyclonedds_uri,
                session_only=True,
                stop_daemon=not args.no_daemon_stop,
                control_service=False,
                run_check_after=args.check,
                skip_install_prompt=args.skip_install_prompt,
                emit_path=args.emit_shell,
            )
        if args.cmd == "status":
            return cmd_status(paths)
        if args.cmd == "check":
            return run_check(paths, run_doctor=args.doctor)
        if args.cmd == "host":
            return cmd_host(paths, args)
        if args.cmd == "init":
            return cmd_init(paths, args)
        if args.cmd == "clean":
            return cmd_clean(paths, args)
        parser.print_help()
        return 2
    except Exception as exc:
        print(c_red(f"✗ 错误：{exc}"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
