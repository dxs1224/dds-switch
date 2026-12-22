# dds-switch

用于 **ROS 2（Humble / Jazzy）** 在 `rmw_zenoh_cpp`、`rmw_fastrtps_cpp`、`rmw_cyclonedds_cpp` 之间一键切换的命令行与终端交互菜单工具，适配小车主机与笔记本从机。

## 核心特性

- **零外部依赖**：仅使用 Bash 与 Python 3 标准库，兼容 Ubuntu 22.04（Humble）/ 24.04（Jazzy）。
- **明确的主/从模式**：安装或首次初始化时手动指定 `--role robot`（小车主机：本机环回 `127.0.0.1` + 管理 Router 服务）或 `--role laptop`（笔记本从机：连接预设小车 IP）。
- **全局 + 临时双生效范围**：`dds use <mode>` 全局生效并立即更新当前终端；`dds temp <mode>` 仅修改当前终端。
- **缺失依赖提醒安装**：切换 `zenoh` / `cyclonedds` 时若未安装对应 `ros-<distro>-rmw-*` 包，交互模式下提示一键 `sudo apt install`。
- **完整网络参数管理**：支持多台小车 IP 预设、`ROS_DOMAIN_ID`、`ROS_LOCALHOST_ONLY`（Jazzy 自动映射为 `ROS_AUTOMATIC_DISCOVERY_RANGE`）与可选 `CYCLONEDDS_URI`。
- **干净接管 `.bashrc` 与备份清理**：`.bashrc` 仅保留一段受管 `source` 块；提供 `dds init` 修复环境与 `dds clean` 清理备份。
- **美观的卡片式终端 UI**：Catppuccin 柔和配色、圆角 Unicode 边框与状态徽章（自动兼容 `NO_COLOR`）。

## 快速安装

> 先确认目标机器已安装所需的 RMW 包（如 `ros-humble-rmw-zenoh-cpp`、`ros-humble-rmw-cyclonedds-cpp`），详情见 [docs/guide.md](docs/guide.md)。

**方式一：`git clone`（推荐）**

```bash
git clone https://github.com/dxs1224/dds-switch.git ~/dds-switch
cd ~/dds-switch
./install.sh --role laptop   # 小车主机端改为：./install.sh --role robot
source ~/.bashrc
```

**方式二：`wget` 下载压缩包**

```bash
wget -O dds-switch.tar.gz https://github.com/dxs1224/dds-switch/archive/refs/heads/main.tar.gz
tar -xzf dds-switch.tar.gz && mv dds-switch-main ~/dds-switch && rm dds-switch.tar.gz
cd ~/dds-switch
./install.sh --role laptop   # 小车主机端改为：./install.sh --role robot
source ~/.bashrc
```

> 若在交互终端运行 `./install.sh` 且未传 `--role`，会弹出菜单提示选择 `[1] 主机 (robot)` 或 `[2] 从机 (laptop)`；非交互环境必须显式传入 `--role`。

## 常用命令

```bash
dds                                 # 打开交互菜单
dds status                          # 查看状态
dds check --doctor                  # 健康检查
dds use zenoh --check               # 全局切换到 Zenoh 并检查
dds use fastdds                     # 全局切回 FastDDS
dds use cyclonedds                  # 全局切换到 CycloneDDS
dds temp cyclonedds --domain 12     # 仅当前终端临时切换
dds host list                       # 查看小车 IP 预设
dds clean                           # 清理 .bashrc 备份与临时文件
```

## 文档

- 完整使用与部署指南：[docs/guide.md](docs/guide.md)（含前置安装、`ROS_DOMAIN_ID` / `ROS_LOCALHOST_ONLY` 原理、全部进阶配置与实拍截图）
- 仓库结构：`bin/dds_switch.py`（核心逻辑）、`shell/dds.sh`（Shell 集成）、`tests/test_dds_switch.py`（单元测试）、`install.sh`（安装/卸载脚本）
