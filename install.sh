#!/usr/bin/env bash
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${HOME}/.local/share/dds-switch"
BIN_DIR="${HOME}/.local/bin"
ROLE=""
HOST_IP=""
LISTEN_PORT=""
DO_INIT=1
INSTALL_SERVICE=0
NO_BASHRC=0
UNINSTALL=0

usage() {
    cat <<'EOF'
用法：./install.sh [选项]
  --role laptop|robot   手动指定节点类型（首次安装必填：robot=小车主机，laptop=笔记本从机）
  --host-ip IP[:PORT]   设置默认小车 Zenoh 地址（从机端）
  --listen-port PORT    设置 Router 监听端口（主机端，默认 7447）
  --install-service     主机端安装并启用 zenoh-router.service
  --no-bashrc           不修改 ~/.bashrc
  --no-init             仅复制程序文件，不执行 init
  --uninstall           卸载 dds-switch 并移除 ~/.bashrc 中的受管块
  -h, --help            显示帮助
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --role) ROLE="$2"; shift 2 ;;
        --host-ip) HOST_IP="$2"; shift 2 ;;
        --listen-port) LISTEN_PORT="$2"; shift 2 ;;
        --install-service) INSTALL_SERVICE=1; shift ;;
        --no-bashrc) NO_BASHRC=1; shift ;;
        --no-init) DO_INIT=0; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "未知参数：$1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ "$UNINSTALL" -eq 1 ]; then
    python3 - <<'PY'
import os
from pathlib import Path

bashrc = Path(os.environ.get("HOME", str(Path.home()))) / ".bashrc"
if bashrc.exists():
    lines = bashrc.read_text(encoding="utf-8").splitlines()
    out, skip = [], False
    for line in lines:
        if line.strip() == "# >>> dds-switch >>>":
            skip = True
            continue
        if line.strip() == "# <<< dds-switch <<<" and skip:
            skip = False
            continue
        if not skip:
            out.append(line)
    bashrc.write_text("\n".join(out).rstrip("\n") + "\n", encoding="utf-8")
PY
    rm -rf "$PREFIX"
    rm -f "$BIN_DIR/dds-switch"
    echo "已卸载 dds-switch（配置文件保留在 ~/.config/dds-switch 和 ~/.config/zenoh）。"
    exit 0
fi

if [ -n "$ROLE" ] && [ "$ROLE" != "laptop" ] && [ "$ROLE" != "robot" ]; then
    echo "错误：--role 仅支持 laptop 或 robot（当前：$ROLE）。" >&2
    exit 2
fi

if [ "$DO_INIT" -eq 1 ] && [ -z "$ROLE" ] && [ ! -f "${DDS_SWITCH_CONFIG_DIR:-$HOME/.config/dds-switch}/config.json" ] && [ ! -t 0 ]; then
    echo "错误：首次初始化必须手动指定节点类型，请传入 --role robot 或 --role laptop。" >&2
    exit 2
fi

command -v python3 >/dev/null 2>&1 || { echo "错误：需要 python3。" >&2; exit 1; }

mkdir -p "$PREFIX/bin" "$PREFIX/shell" "$BIN_DIR"
cp "$SRC_DIR/bin/dds_switch.py" "$PREFIX/bin/dds_switch.py"
cp "$SRC_DIR/shell/dds.sh" "$PREFIX/shell/dds.sh"
chmod +x "$PREFIX/bin/dds_switch.py"

cat > "$BIN_DIR/dds-switch" <<EOF
#!/usr/bin/env bash
exec python3 "$PREFIX/bin/dds_switch.py" "\$@"
EOF
chmod +x "$BIN_DIR/dds-switch"

echo "已安装程序到 $PREFIX，命令入口：$BIN_DIR/dds-switch"

if [ "$DO_INIT" -eq 1 ]; then
    init_args=(--shell-script "$PREFIX/shell/dds.sh" init)
    [ -n "$ROLE" ] && init_args+=(--role "$ROLE")
    [ -n "$HOST_IP" ] && init_args+=(--host-ip "$HOST_IP")
    [ -n "$LISTEN_PORT" ] && init_args+=(--listen-port "$LISTEN_PORT")
    [ "$NO_BASHRC" -eq 1 ] && init_args+=(--no-bashrc)
    [ "$INSTALL_SERVICE" -eq 1 ] && init_args+=(--install-service)
    python3 "$PREFIX/bin/dds_switch.py" "${init_args[@]}"
fi
