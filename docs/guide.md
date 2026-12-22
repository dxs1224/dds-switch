# dds-switch 使用指南

面向机器人端（主机 `yhs`）与笔记本端（从机）的 **ROS 2 中间件（RMW / DDS）一键切换工具**。  
用来替代手工修改 `~/.bashrc`、`~/.config/zenoh/*.json5`、启停 `zenoh-router.service` 与重启 `ros2 daemon` 的繁琐流程。

---

## 1. 工具简介与选型

### 1.1 这是什么工具？

`dds-switch`（终端简称 `dds`）是一个**零外部依赖**（仅 Bash + Python 3 标准库）的命令行与交互菜单工具：

- **明确的主/从模式**：安装或首次初始化时手动指定 `--role robot`（小车主机：本地节点连 `127.0.0.1` + 管理 Router 服务）或 `--role laptop`（笔记本从机：连预设的小车 IP）。
- **三种 RMW 一键切换**：`zenoh`、`fastdds`、`cyclonedds`。
- **全局 + 临时双模式**：`dds use` 改全局并立即作用于当前终端；`dds temp` 仅改当前终端。
- **不污染 `~/.bashrc`**：`.bashrc` 中只挂载一段受管 `source` 块，避免反复追加、注释变量。
- **切换即联动**：自动执行 `ros2 daemon stop`；主机端全局切换联动启停 `zenoh-router.service`；支持健康检查与 TCP 连通性验证。

### 1.2 三种 RMW 模式怎么选？

| 模式 | RMW 实现 | 主机与从机配置差异 | 推荐场景 |
| --- | --- | --- | --- |
| `zenoh` | `rmw_zenoh_cpp` | **有区别**（星型拓扑）：主机跑 `zenohd` 监听 `0.0.0.0:7447`，本机节点连 `127.0.0.1:7447`；从机直接连 `<小车IP>:7447` | **WiFi 无线调试、跨网段、高带宽低延迟**（无组播风暴） |
| `fastdds` | `rmw_fastrtps_cpp` | **完全一致**，无需额外配置文件 | ROS 2 默认模式，本机仿真、有线直连或通用排查 |
| `cyclonedds` | `rmw_cyclonedds_cpp` | 不配 XML 时完全一致；若使用 `cyclonedds.xml`，区别仅在网卡名（如 `wlp0s20f3` / `wlan0`）与对端 `Peer` IP | 需要精确控制网卡或单播 Peer 的场景 |

### 1.3 Humble 与 Jazzy 兼容性

- **工具本身通用**：`dds-switch` 同时兼容 Humble 与 Jazzy（Jazzy 已弃用 `ROS_LOCALHOST_ONLY`，工具会自动映射为 `ROS_AUTOMATIC_DISCOVERY_RANGE`）。
- **跨版本通信不建议直连**：无论传统 DDS 还是 `rmw_zenoh_cpp`，Humble 与 Jazzy 之间存在线上协议/发现差异，**请确保通信两端保持相同的 ROS 2 发行版**。

---

## 2. 前置依赖安装（使用前必看）

在运行 `dds-switch` 切换之前，请确保对应 RMW 实现已安装（`rmw_fastrtps_cpp` 随 ROS 2 默认自带，无需额外安装）。

### 2.1 安装 RMW 包（主机与从机均需按需安装）

以 **ROS 2 Humble** 为例（Jazzy 将 `humble` 替换为 `jazzy`）：

```bash
sudo apt update

# 如需使用 Zenoh
sudo apt install -y ros-humble-rmw-zenoh-cpp

# 如需使用 CycloneDDS
sudo apt install -y ros-humble-rmw-cyclonedds-cpp
```

> **自动提示安装**：如果切换 `cyclonedds` 或 `zenoh` 时检测到本机缺少对应的 `ros-<distro>-rmw-*` 包，`dds-switch` 会在交互模式下主动提示，**输入 `y` 即可自动执行 `sudo apt install` 并继续完成切换**。

### 2.2 主机端安装 Zenoh Router（`zenohd`）

仅**小车端（主机）**使用 `zenoh` 模式时需要安装 `zenohd`，推荐从官方下载对应架构的 `standalone.zip`（如 `v1.7.2+`）：

- Eclipse 官方下载目录（1.7.2）：https://download.eclipse.org/zenoh/zenoh/1.7.2/
- GitHub Releases（查看最新版）：https://github.com/eclipse-zenoh/zenoh/releases

可通过 `uname -m` 查看主机架构后直接用 `wget` 下载安装：

```bash
# x86_64 架构（1.7.2）
wget https://download.eclipse.org/zenoh/zenoh/1.7.2/zenoh-1.7.2-x86_64-unknown-linux-gnu-standalone.zip

# ARM64 / aarch64 架构（1.7.2）
# wget https://download.eclipse.org/zenoh/zenoh/1.7.2/zenoh-1.7.2-aarch64-unknown-linux-gnu-standalone.zip

unzip zenoh-*.zip
chmod +x zenohd
sudo mv zenohd /usr/local/bin/
zenohd --version
```

### 2.3 安装 `dds-switch`

**方式一：`git clone`（推荐）**

```bash
git clone https://github.com/dxs1224/dds-switch.git ~/dds-switch
cd ~/dds-switch
./install.sh --role laptop   # 小车主机端改为：./install.sh --role robot
source ~/.bashrc             # 或直接新开终端
```

**方式二：`wget` 下载压缩包**

```bash
wget -O dds-switch.tar.gz https://github.com/dxs1224/dds-switch/archive/refs/heads/main.tar.gz
tar -xzf dds-switch.tar.gz && mv dds-switch-main ~/dds-switch && rm dds-switch.tar.gz
cd ~/dds-switch
./install.sh --role laptop   # 小车主机端改为：./install.sh --role robot
source ~/.bashrc             # 或直接新开终端
```

> 首次安装若未传 `--role` 且在交互终端中运行，会提示选择 `[1] 主机 (robot)` 或 `[2] 从机 (laptop)`；非交互环境必须显式传入 `--role`。  
> 若新小车尚未配置 `zenoh-router.service`，可加上 `--install-service`：`./install.sh --role robot --install-service`。  
> 如需指定默认小车 IP（从机端），可加 `--host-ip 192.168.1.102:7447`。

---

## 3. 快速上手与常用操作

### 3.1 交互式菜单（最推荐）

直接输入 `dds` 打开菜单，按数字选择模式、小车 IP、临时切换、健康检查或清理备份：

```bash
dds
```

![交互式菜单](images/01-menu.png)

### 3.2 查看当前状态

查看节点类型、ROS 2 版本、全局默认与当前终端的 RMW、Domain ID、小车预设及 Router 服务状态：

```bash
dds status
```

![笔记本端查看状态](images/02-laptop-status.png)

### 3.3 全局切换（所有新终端 + 当前终端立即生效）

```bash
dds use zenoh --check       # 切换到 Zenoh 并同时做健康检查
dds use fastdds             # 切回 FastDDS（自动 unset Zenoh 变量）
dds use cyclonedds          # 切换到 CycloneDDS
```

![笔记本端全局切换到 Zenoh](images/03-laptop-use-zenoh.png)

### 3.4 临时切换（仅当前终端，不改全局）

适合临时开一个终端用其他 RMW 或 `ROS_DOMAIN_ID` 调试，不影响其他终端和现有 `rmw_*.json5`：

```bash
dds temp cyclonedds --domain 12 --check
dds status
```

![临时切换仅影响当前终端](images/04-laptop-temp-cyclonedds.png)

### 3.5 远端小车端（`yhs`）常用检查

通过 `ssh yhs@192.168.1.102`（或 `sb` 选择 `Magic`）登录小车后，使用同样的 `dds` 命令：

```bash
ssh yhs@192.168.1.102
dds status
dds check
```

![小车端状态与健康检查](images/06-robot-status-check.png)

### 3.6 切回 FastDDS 并用 `ros2 doctor` 验证

```bash
dds use fastdds --domain default
dds check --doctor
```

![切回 FastDDS 与 ros2 doctor 验证](images/07-doctor-check.png)

---

## 4. 进阶配置与全部操作

### 4.1 理解 `ROS_DOMAIN_ID` 与 `ROS_LOCALHOST_ONLY`

在多机协作或多人共用同一 WiFi 时，经常会用到这两个网络隔离变量：

- **`ROS_DOMAIN_ID`（域 ID，取值 `0–232`，默认 `0`）**  
  相当于**“通信频道”**。只有 `ROS_DOMAIN_ID` 相同的 ROS 2 节点才能互相发现和收发话题。多人同时在同一实验室调试多台机器人时，给每组人分配不同的 ID（如 `10`、`20`）即可互不干扰。
- **`ROS_LOCALHOST_ONLY`（仅本机回环，`0` 或 `1`）**  
  - `0`：允许局域网内其他机器发现并通信（**小车与笔记本联调时应设为 `0`**）。
  - `1`：只允许本机回环（`127.0.0.1`）通信，隔离外部网络干扰（适合单机仿真/开发）。
  - **ROS 2 Jazzy 注意**：`ROS_LOCALHOST_ONLY` 已被弃用，改为 `ROS_AUTOMATIC_DISCOVERY_RANGE`（`SUBNET` 对应局域网，`LOCALHOST` 对应仅本机）。`dds-switch` 会按检测到的 ROS 版本自动映射。

设置示例：

```bash
# 全局设置 Domain ID 为 42，并开启局域网互通
dds use fastdds --domain 42 --localhost 0

# 仅当前终端隔离为本机仿真
dds temp fastdds --domain 99 --localhost 1

# 恢复默认 Domain ID (0)
dds use fastdds --domain default

# Jazzy 显式指定发现范围
dds use fastdds --discovery-range LOCALHOST
```

### 4.2 小车 IP 预设管理（客户改 IP 时使用）

默认内置 `default` → `tcp/192.168.1.102:7447`。若个别客户修改了小车 IP，可随时维护多个预设（各机器独立保存）：

```bash
dds host add custA 192.168.10.50:7447   # 新增或更新预设（可只写 IP，默认端口 7447）
dds host list                           # 查看所有预设
dds host use custA                      # 设为默认预设（并更新 rmw_laptop.json5）
dds host rm custA                       # 删除预设（至少保留一个）

# 切换时直接使用预设名或临时 IP
dds use zenoh --host custA
dds temp zenoh --host 192.168.10.50:7447
```

![管理小车 IP 预设](images/05-host-presets.png)

### 4.3 自定义 CycloneDDS XML 配置（`CYCLONEDDS_URI`）

工具在初始化时会自动检测 `~/.config/cyclonedds/cyclonedds.xml` 并记住其路径。切换时可按需覆盖或清除：

```bash
dds use cyclonedds --cyclonedds-uri ~/.config/cyclonedds/my.xml   # 指定其他 XML
dds use cyclonedds --cyclonedds-uri none                          # 清除 XML，使用默认配置
```

### 4.4 控制自动化联动参数

- `--no-daemon-stop`：切换时跳过 `ros2 daemon stop`。
- `--no-service`：主机端全局切换时跳过 `sudo systemctl start/stop zenoh-router.service`。
- `--skip-install-prompt`：缺失 RMW 包时不进行交互询问（适合自动化脚本）。
- `--check`：切换完成后自动运行健康检查。

### 4.5 初始化配置 / 修复环境（`dds init`）

`dds init` 是**幂等**的（可重复执行，不会把 `.bashrc` 改乱），主要做三件事：

1. 补齐缺失的 `~/.config/zenoh/*.json5`、`config.json`、`current.env`（默认保留已有自定义配置，加 `--overwrite-zenoh` 才会强制覆盖）。
2. 自动备份 `~/.bashrc` 后，注释掉顶层硬编码的旧 `RMW_IMPLEMENTATION` / `ZENOH_SESSION_CONFIG_URI` / `ROS_DOMAIN_ID` 等导出（不动内部代码），确保只有唯一一段 `# >>> dds-switch >>>` 加载块。
3. 主机端加上 `--install-service` 可自动生成并启用 `/etc/systemd/system/zenoh-router.service`。

常用参数：

```bash
dds init --role robot                    # 首次初始化（小车主机端，必填 --role）
dds init --role laptop                   # 首次初始化（笔记本从机端，必填 --role）
dds init                                 # 已有 config.json 时保留原 role 并修复配置/.bashrc
dds init --host-ip 192.168.10.50:7447    # 设置默认小车 IP
dds init --listen-port 7448             # 修改主机 Router 监听端口
dds init --overwrite-zenoh              # 强制按默认模板重写 ~/.config/zenoh/*.json5
dds init --no-bashrc                    # 只初始化配置文件，不改 ~/.bashrc
dds init --install-service              # 主机端安装并启用 zenoh-router.service
```

### 4.6 清理备份与临时文件（`dds clean`）

每次执行 `dds init` 都会在 `~/.config/dds-switch/` 下生成一份 `bashrc.backup.YYYYMMDD_HHMMSS`；临时切换 Zenoh 模式时也会在 `tmp/` 下生成临时 json5 文件。可使用 `dds clean` 一键清理：

```bash
dds clean                  # 交互查看备份列表并选择清理方式
dds clean --keep 1         # 仅保留最近 1 份备份，清理其余备份与临时文件
dds clean --all            # 清理全部备份与临时文件
dds clean --all --yes      # 无确认直接清理（适合脚本）
dds clean --all --include-legacy   # 同时清理旧版 ros2-rmw-switch 残留
```

### 4.7 配置文件与目录说明

| 路径 | 作用 |
| --- | --- |
| `~/.local/share/dds-switch/` | 程序本体与 Shell 集成脚本 `shell/dds.sh` |
| `~/.local/bin/dds-switch` | 非交互场景可直接调用的 CLI 入口 |
| `~/.config/dds-switch/config.json` | 节点类型、小车 IP 预设、默认 Domain ID 等 |
| `~/.config/dds-switch/current.env` | 当前全局生效的环境变量（全局切换只重写此文件） |
| `~/.config/dds-switch/bashrc.backup.*` | `init` 自动生成的 `.bashrc` 备份 |
| `~/.config/zenoh/*.json5` | Zenoh Router / Robot / Laptop 配置文件 |

### 4.8 卸载

```bash
cd ~/dds-switch
./install.sh --uninstall
```

卸载会移除安装目录、`~/.local/bin/dds-switch` 与 `~/.bashrc` 中的受管块；配置文件保留在 `~/.config/dds-switch/` 与 `~/.config/zenoh/`，确认不需要后可手动删除。

---

## 5. 常见问题排查

1. **输入 `dds` 提示 `command not found`**  
   当前终端是在安装前打开的，执行 `source ~/.bashrc` 或新开终端即可。
2. **切换后 `ros2 topic list` 看不到话题**  
   - 核对两端 `dds status` 中的 **RMW 实现** 和 **`ROS_DOMAIN_ID`** 是否一致，以及 `ROS_LOCALHOST_ONLY` 是否为 `0`（Jazzy 为 `SUBNET`）。
   - 两端运行 `dds check`：确认从机端 `TCP <小车IP>:7447 可达`、主机端 `zenoh-router.service: active=active`。
   - 切换前已经启动的业务节点不会自动换 RMW，请重启相关节点。
3. **主机端切换时提示无 `sudo` 权限**  
   非交互场景下会给出手动命令提示（如 `sudo systemctl start zenoh-router.service`）；交互终端中直接执行会正常提示输入密码；仅需测试时可用 `dds temp` 或 `--no-service`。
4. **切换 `cyclonedds` 提示缺少包**  
   在交互终端确认安装（自动执行 `sudo apt install -y ros-<distro>-rmw-cyclonedds-cpp`），或按提示先 `sudo apt update` 后重试。
