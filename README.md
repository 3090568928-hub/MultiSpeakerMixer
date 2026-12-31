# 多 USB 音箱零延迟混音控制台（MultiSpeakerMixer）

> 配合 VB-Audio Matrix 实现单台 Windows 主机多只 USB 音箱锁步总控、LUT 响度校准、0.5 ms 延迟对齐与无焦点分层音量浮窗。

[![CI](https://github.com/3090568928-hub/MultiSpeakerMixer/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/MultiSpeakerMixer/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v1.0.1-2563eb)](CHANGELOG.md)
[![Runtime](https://img.shields.io/badge/windows%20%7C%20python-3.10%2B%20%7C%20Stdlib%20%2B%20Pillow%20OSD-0f766e)](requirements.txt)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

在单台 Windows PC 上同时驱动多只 USB 音箱时，3.5 mm 一分二易引入共地底噪，蓝牙/Wi-Fi 转发存在数十至数百毫秒漂移，系统自带「侦听此设备」则会叠加额外重采样延迟且无法分轨调音。MultiSpeakerMixer 依托纯数字全 USB 拓扑与独立安装的 [VB-Audio Matrix](https://vb-audio.com/Matrix/)，提供采样级锁步数字总控、按一致听感响度曲线对齐的独立硬件推子、`0.5 ms` 步进延迟补偿及 Win11 风格无焦点音量浮窗。

## 目录导航

- [系统架构与双层音量模型](#系统架构与双层音量模型)
- [核心功能与 v1.0.1 特性](#核心功能与-v101-特性)
- [安装、配置与 CLI 速查](#安装配置与-cli-速查)
- [本地 Web API 与配置文件说明](#本地-web-api-与配置文件说明)
- [设计原则与安全边界](#设计原则与安全边界)
- [项目目录结构](#项目目录结构)
- [离线测试与验证](#离线测试与验证)
- [常见问题与排障](#常见问题与排障)
- [开源协议与英文摘要](#开源协议与英文摘要)

---

## 系统架构与双层音量模型

### 方案对比

| 常见接法 | 主要局限 |
| :--- | :--- |
| 3.5 mm 一分二 / AUX 串联 | USB 供电设备共地引入底噪电流声，线缆杂乱 |
| 音箱自带 AUX / Wi-Fi 投射 | 传输延迟达数十至数百毫秒，多箱声音易脱节产生回声 |
| Windows「立体声混音」/「侦听此设备」 | 叠加额外重采样延迟，无法独立分轨调音，重启易失效 |
| 直接接入多路 USB 播放端点 | Windows 仅向单个默认设备输出，各音箱音量曲线不一致 |

MultiSpeakerMixer 通过纯数字全 USB 连接消除模拟地环路底噪，并依托 VB-Audio Matrix 将同一路虚拟输入零延迟扇出至全部音箱端点。

```mermaid
flowchart LR
    Apps["应用 / 游戏 / 浏览器音频"] --> Vin["VBMatrix In (默认虚拟输出)"]
    Vin --> Matrix["VB-Audio Matrix 引擎 (交叉点 / 总控 / Solo / 延迟)"]
    Matrix --> Spk["多路 USB 音箱 (WIN1 / WIN2 / 桌面箱)"]
    Keys["键盘音量键"] --> OSD["app.fluent_volume_osd (无焦点分层浮窗)"]
    OSD -->|"VBAN-TEXT UDP 127.0.0.1:6980"| Matrix
    UI["Web 控制台 (127.0.0.1 随机端口 + X-UI-Token)"] -->|"VBAN-TEXT"| Matrix
    UI -->|"CoreAudio IAudioEndpointVolume + LUT"| Spk
    State["state.json"] <--> OSD
    State <--> UI
    Sync["app.volume_sync 守护进程"] -->|"变更同步 / 开机恢复"| Matrix
    State --> Sync
```

**双层独立音量控制**：

1. **数字总控增益（Master Gain）**：通过 VBAN-TEXT 同步调整 Matrix 交叉点增益，响应键盘音量键与控制台主推子，全部音箱采样级锁步联动。
2. **单箱硬件音量（Hardware Volume）**：经 Windows CoreAudio 调节各音箱自身放大器，结合校准后的 **LUT**（百分比 ↔ dB），使不同品牌音箱在同一刻度下呈现一致的听感响度。

---

## 核心功能与 v1.0.1 特性

| 模块 | 文件 | 核心能力 |
| :--- | :--- | :--- |
| **设备正则匹配与编组** | `app/audio_endpoints.py` | 按大小写不敏感正则匹配 Windows 播放端点（耐插拔与 `2- Speakers` 重命名，最多 `32` 台设备）；`group` 字段支持左右声道成对联动。 |
| **单箱 LUT 响度校准** | `app/lut_calibrator.py` | 记录百分比到 dB 映射（默认 `14` 个目标点 `0..100`），提供精确逆查与保序回归平滑（pool-adjacent-violators）；内置控制台向导与 CLI 抓点工具。 |
| **0.5 ms 延迟对齐** | `app/delay_tuner.py` | 逐槽位调节 `0–250 ms` 输出延迟（精确对齐 `0.5 ms` 网格），支持 `--normalize` 一键归一化、持久化至 `config/devices.json` 及开机自动恢复。 |
| **Solo 与配置热切换** | `app/profiles.py` / `app/console_server.py` | 支持单轨 Solo / A-B 对比监听（关窗自动恢复全开）；通过 `config/profiles.json` 热切 Matrix XML 预设并自动刷新端点名称。 |
| **Fluent 分层音量浮窗** | `app/fluent_volume_osd.py` | 纯 Win32 + Pillow 绘制 `32` 位预乘 Alpha、鼠标穿透、永不抢焦点的胶囊浮窗（单实例锁端口 `59876`）。v1.0.1 将圆角描边与内高光迁移至独立 `rim` 图层并以预乘 `RGBa` 降采样，同时在淡入淡出期间复用 BGRA 缓冲。 |
| **同步守护进程** | `app/volume_sync.py` | 监听状态变更并向 Matrix 重放增益与延迟（单实例锁端口 `59877`），支持 `--boot-restart` 登录后洁净重启音频引擎。 |

### 单箱 LUT 响度校准流程

支持与 Windows 同步硬件音量的智能音箱，会在每个刻度回报对应 dB 值。采集若干样本即可生成听感一致的响度曲线：

1. 打开控制台「扫描与响度校准」，在步骤 2 中选择目标音箱。
2. 在音箱自带 App 或遥控器中将其音量调至高亮目标百分比（默认 `0, 5, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 100`）。
3. 点击 **Capture current dB** 记录当前 dB 值（至少 `2` 点，建议 `8–14` 点；可用 **Probe dB** 试听任意电平）。
4. 保存时自动排序、合并重复项，并通过保序回归平滑微小的非单调采集噪声。

不含硬件音量同步的音箱无需设置 `volume_lut`，将沿用 Windows 默认标量曲线。

### 0.5 ms 延迟对齐步骤

1. 播放节奏分明的鼓点音频，打开控制台「延迟对齐」面板。
2. 逐步增大**先发声**音箱的毫秒延迟（步进 `0.5 ms`，范围 `0–250 ms`），直至多箱声像收敛为一点。
3. 点击 **Normalize** 将最慢音箱归零并整体平移相对延迟，保存后由 `app.volume_sync` 在每次开机时自动恢复。

---

## 安装、配置与 CLI 速查

### 安装步骤

1. 从 [VB-Audio Matrix](https://vb-audio.com/Matrix/) 官网安装音频引擎（本仓库不含任何第三方二进制）。在 Matrix 内将虚拟输入 `VAIO1` 路由至各 USB 音箱槽位（`WIN1`、`WIN2` 等），将 **VBMatrix In 1** 设为系统默认播放设备，并启用 VBAN 文本指令接收（默认 `127.0.0.1:6980`，流名 `Command1`）。
2. 安装本仓库（Python `3.10+`，用户级安装无需管理员权限；核心与测试零依赖，仅 OSD 渲染需 `Pillow>=10.0`）：

```powershell
git clone https://github.com/3090568928-hub/MultiSpeakerMixer.git
cd MultiSpeakerMixer
python -m pip install -r requirements.txt

# 预览安装与注册当前用户登录自启（浮窗 + 同步守护）
powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterStartup

# 卸载预览与清理用户数据
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -PurgeData
```

可选本地编译无控制台 OSD 原生启动器（仓库不内置 `.exe`）：

```bat
%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /target:winexe ^
    /out:VolumeOsdLauncher.exe launcher\VolumeOsdLauncher.cs
```

### 全部命令行速查

| 命令 | 主要参数 | 用途 |
| :--- | :--- | :--- |
| `launch_console.cmd` / `pythonw launch_console.py` | — | 启动深蓝灰单实例 Web 控制台窗口（关窗即退） |
| `python -m app.console_server` | `--no-browser` / `--port 0` | 仅启动回环 API 服务或固定端口（默认随机） |
| `python -m app.lut_calibrator list` | — | 列出当前活跃播放端点及配置匹配状态 |
| `python -m app.lut_calibrator show` | `--device <id>` | 查看指定设备的 LUT 响度曲线 |
| `python -m app.lut_calibrator capture` | `--device <id>` / `--targets` / `--write` | 交互采集百分比与 dB 并写入 `config/devices.json` |
| `python -m app.delay_tuner` | `--show` / `--set ID=MS` / `--normalize` / `--save` / `--dry-run` | 查看、设定、归一化并保存 `0–250 ms` 输出延迟 |
| `python -m app.fluent_volume_osd` | `--daemon` / `--preview PCT --save osd.png --render-only --scale` / `--muted` / `--set-default` / `--check` | 启动音量键接管浮窗、渲染预览帧或切换默认输出 |
| `python -m app.volume_sync` | `--once` / `--watch` / `--boot-restart` / `--dry-run` | 单次/常驻同步 Matrix 状态或登录后重启引擎 |
| `python -m app.audio_endpoints` | — | 枚举当前 Windows 活跃音频播放端点 |

---

## 本地 Web API 与配置文件说明

### `config/devices.json` 关键字段（模板见 `config/devices.example.json`）

| 字段 | 约束与说明 |
| :--- | :--- |
| `devices[].id` | 唯一标识（仅 `a-z0-9_-`） |
| `devices[].match` | 匹配 Windows 端点名称的正则（忽略大小写，上限 `200` 字符） |
| `devices[].matrix_slot` | Matrix 输出槽位（如 `WIN1`，仅纯硬件控制可省略） |
| `devices[].routes` | `[[in_ch, out_ch], ...]` 路由映射（整数 `1..64`） |
| `devices[].volume_lut` | 可选 `[[percent, dB], ...]`（百分比严格递增，dB 单调非递减） |
| `devices[].gain_offset_db` | 叠加在总控上的单箱偏置（`-30 .. +12 dB`） |
| `devices[].delay_ms` / `group` | 输出延迟（`0..250 ms`）及同组推子联动标识 |
| `matrix.*` / `master.*` | 仅限回环的 VBAN 地址与虚拟输入槽位；总控范围与音量键步进 |

### 控制台 HTTP API（均须 `X-UI-Token` 与 `Host`/`Origin` 校验）

| 方法 | 路径 | 功能 |
| :--- | :--- | :--- |
| `GET` | `/api/state`, `/api/scan` | 获取控制台完整状态快照；扫描当前播放端点 |
| `POST` | `/api/strip/volume`, `/api/master`, `/api/solo` | 调节单箱音量/静音、数字总控、Solo/A-B 独听 |
| `POST` | `/api/delay`, `/api/delay/save` | 实时调整并持久化延迟表 |
| `POST` | `/api/profile`, `/api/restart-engine` | 热切 Matrix XML 预设与重启音频引擎 |
| `POST` | `/api/calibration/capture`, `/api/calibration/probe`, `/api/calibration/save` | LUT 采样当前 dB、试听探测 dB 与保存曲线 |
| `POST` | `/api/config/save`, `/api/bye` | 校验并原子保存设备配置；关闭控制台服务 |

---

## 设计原则与安全边界

- **严格回环鉴权**：控制台仅绑定 `127.0.0.1` 随机端口，强制常量时间校验每次启动生成的 `X-UI-Token`，执行 `Host` 白名单（防 DNS Rebinding）、`Origin` / `Sec-Fetch-Site` CSRF 校验、`64 KB` JSON 请求体上限、含随机 nonce 的严格 CSP 与 `X-Frame-Options: DENY`。
- **VBAN 注入防护**：因 VBAN-TEXT 协议本身无认证，`matrix.vban_host` 强制限定本机回环；单包载荷限 `1436` 字节（`VBAN_MAX_PAYLOAD`），全部指令构造器严格校验槽位名、声道号与路径，杜绝 `;` 指令注入。
- **配置隔离与原子写入**：Matrix XML 预设路径经 `paths.safe_child` 限定于 `config/profiles/` 内（拦截 `..`、盘符、UNC、ADS 与保留设备名）；配置先校验再通过 `atomic_write_text` 原子落盘。
- **低权限自启**：登录计划任务仅按当前用户 `RunLevel Limited` 注册；VB-Audio Matrix 与 VBAN 为第三方软件，遵循 VB-Audio 官方许可，本仓库不包含其二进制文件。

---

## 项目目录结构

```text
MultiSpeakerMixer/
├── .github/workflows/ci.yml      # windows-latest Python 3.12 离线 CI
├── CHANGELOG.md                  # v1.0.1 变更记录
├── LICENSE                       # MIT 许可证
├── README.md                     # 项目首页文档
├── install.ps1 / uninstall.ps1   # 用户级安装、自启注册与卸载脚本
├── launch_console.cmd / .py      # 控制台启动入口
├── launcher/VolumeOsdLauncher.cs # 可选原生无控制台 OSD 启动器源码
├── requirements.txt              # 可选 OSD 依赖（Pillow>=10.0）
├── config/                       # devices.example.json / profiles.example.json
├── ui/index.html                 # 深蓝灰零构建控制台界面
├── app/
│   ├── audio_endpoints.py        # CoreAudio COM 枚举、正则匹配与音量控制
│   ├── config.py                 # 严格配置与预设 Schema 校验加载器
│   ├── console_server.py         # 回环 API 服务与 Edge/Chrome App 窗口宿主
│   ├── delay_tuner.py            # 0.5 ms 延迟量化、归一化与 XML 解析
│   ├── fluent_volume_osd.py      # 32 位预乘 Alpha 浮窗与音量键守护
│   ├── lut_calibrator.py         # 保序回归平滑、逆查与交互校准 CLI
│   ├── paths.py                  # 安全子路径、原子写入、单实例锁与日志轮转
│   ├── profiles.py               # Matrix XML 名称同步与预设热切
│   ├── security.py               # Host/Origin/CSRF/Token/体积统一门禁
│   ├── vban.py                   # VBAN-TEXT 封包与防注入指令构造
│   └── volume_sync.py            # 总控状态同步与开机重启守护
└── tests/                        # 74 项离线无硬件单测（7 个测试模块）
```

---

## 离线测试与验证

CI 在 `windows-latest`（Python `3.12`）零音频硬件、纯标准库条件下运行全部 **74** 项测试：

```powershell
python -B -m compileall -q app tests launch_console.py
python -B -m unittest discover -s tests -v
```

支持通过 `MSM_PRIVACY_DENYLIST` 环境变量或 `.privacy-denylist` 文件扩展 `tests/test_privacy.py` 隐私词表。

---

## 常见问题与排障

| 现象 | 排查与解决方法 |
| :--- | :--- |
| 控制台能打开但调节总控无反应 | 确认 VB-Audio Matrix 已启动、已开启 VBAN-TEXT 接收（默认 `127.0.0.1:6980`），且 `Command1` 流名一致。 |
| 某只音箱音量刻度与实际听感差异大 | 运行控制台「扫描与响度校准」向导或 `python -m app.lut_calibrator capture --device <id> --write` 建立 LUT。 |
| 重启电脑后延迟或音箱顺序错乱 | 在延迟面板点击保存（持久化至 `config/devices.json`），并确认已通过 `install.ps1 -RegisterStartup` 启用 `volume_sync`。 |
| 音量浮窗未能弹出 | 确认已安装 `Pillow>=10.0`，且未重复运行占用端口 `59876` 的旧浮窗实例。 |

---

## 开源协议与英文摘要

本项目采用 [MIT License](LICENSE) 开源发布。

<details>
<summary>English Documentation</summary>

# MultiSpeakerMixer v1.0.1

Zero-latency mixing console for multiple USB speakers on a single Windows PC paired with [VB-Audio Matrix](https://vb-audio.com/Matrix/) (installed separately).

Repository: [https://github.com/3090568928-hub/MultiSpeakerMixer](https://github.com/3090568928-hub/MultiSpeakerMixer)

## Highlights

- **Pure-digital two-layer control**: sample-accurate master gain via VBAN-TEXT (`127.0.0.1:6980`) plus per-speaker CoreAudio hardware volume calibrated with monotonic isotonic-smoothed LUTs.
- **0.5 ms latency alignment**: per-slot delay tuning (`0–250 ms`), one-click `--normalize`, persisted in `config/devices.json` and restored by `app.volume_sync`.
- **Fluent layered OSD (v1.0.1)**: 32-bit premultiplied-alpha, 4× supersampled in `RGBa` with cached BGRA fade buffers and independent `rim` highlight layer (pure Win32 + Pillow, no tkinter).
- **Security**: `127.0.0.1` random port, constant-time `X-UI-Token`, `Host`/`Origin`/`Sec-Fetch-Site`, 64 KB JSON cap, nonce CSP, loopback-only VBAN command validation, `config/profiles/` confinement, and `RunLevel Limited` startup tasks.

## Quick Start & Tests

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterStartup
.\launch_console.cmd
python -m unittest discover -s tests -v
```

74 offline hardware-free unit tests. Licensed under [MIT](LICENSE).

</details>
