# MultiSpeakerMixer

**Zero-latency mixing console for many USB speakers on one Windows PC.**
**一台 Windows 电脑驱动多只 USB 音箱的零延迟混音控制台。**

![platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078d4)
![python](https://img.shields.io/badge/python-3.10%2B-3776ab)
![deps](https://img.shields.io/badge/runtime%20deps-Pillow%20only-34d399)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

English | [中文](#中文说明)

---

## The problem

You own two smart speakers and a desktop USB stereo set. You want them all to play the PC's
audio *together*. Every obvious route hurts:

| Route | What goes wrong |
| --- | --- |
| 3.5 mm splitter / AUX daisy-chain | **Ground-loop hum** (shared ground between USB-powered gear) and a cable mess |
| Speaker's own AUX / Wi-Fi cast | **Tens to hundreds of ms of latency**; speakers drift apart, echoes |
| Windows "Stereo Mix" / *Listen to this device* | Extra resampling latency, no per-speaker gain, breaks on reboot |
| Several USB endpoints in Windows | Windows plays to **one** default device; every speaker has its own volume curve; volume keys only move one of them |

**MultiSpeakerMixer** fixes the control side of a pure-digital, all-USB setup:

* every speaker gets its signal over USB (no analog ground path, no hum);
* [VB-Audio Matrix](https://vb-audio.com/Matrix/) fans one virtual input out to all USB
  endpoints inside a single low-latency audio engine;
* this project gives that engine a **console**: one master fader, per-speaker hardware
  faders that share one *perceived* volume scale, latency alignment in 0.5 ms steps,
  profile hot-switching and a Win11-grade volume OSD on your keyboard's volume keys.

## Architecture

```mermaid
flowchart LR
    apps["Apps / games / browser"] --> vin["VBMatrix In (virtual default output)"]
    subgraph matrix["VB-Audio Matrix engine"]
        vin --> xp["Crosspoints VAIO1.IN[n] to WINk.OUT[m]<br/>master gain, solo, per-slot delay"]
    end
    xp --> s1["USB speaker L"]
    xp --> s2["USB speaker R"]
    xp --> s3["USB desktop stereo"]
    keys["Volume keys"] --> osd["fluent_volume_osd<br/>keyboard hook + layered OSD"]
    osd -- "VBAN-TEXT UDP 127.0.0.1:6980" --> xp
    ui["Web console (127.0.0.1, token)"] -- "VBAN-TEXT" --> xp
    ui -- "CoreAudio IAudioEndpointVolume + LUT" --> s1
    ui -- "CoreAudio" --> s2
    ui -- "CoreAudio" --> s3
    state[("state.json")] <--> osd
    state <--> ui
    sync["volume_sync daemon"] -- "re-apply on change / boot" --> xp
    state --> sync
```

Two independent volume layers, on purpose:

1. **Master gain** (Matrix crosspoints, digital, sample-accurate) - moved by the volume keys
   and the master fader; every speaker follows in lock-step.
2. **Hardware volume** (each speaker's own amplifier via CoreAudio) - set once per speaker to
   balance them. A calibrated **LUT** makes "40 %" mean the same loudness on every model.

## Features

* **Any number of speakers**, matched to Windows endpoints by regex (survives re-plugging and
  Windows' `2- Speakers` renames); stereo pairs can be linked to one fader (`group`).
* **Per-speaker volume LUT** (percent -> dB) with exact inverse, isotonic smoothing of noisy
  captures and a **scan + calibration wizard** in the console.
* **Latency alignment**: per-output delay 0-250 ms in 0.5 ms steps, one-click normalize,
  persisted to your config and re-applied at boot.
* **Solo / A-B listening** per strip; closing the console restores all speakers.
* **Matrix profile hot-switch** (`config/profiles.json`), device names auto-refreshed in the
  XML, audio engine re-clocked in one go. `Ctrl+R` restarts the engine.
* **Fluent "Option B" OSD**: 32-bit premultiplied-alpha layered window, 4x supersampled
  hollow thin-line speaker glyph, capsule thumb, smooth fade, click-through, never steals
  focus. Pure Win32 + Pillow - no tkinter.
* **Polished console**: deep slate-blue (not pitch black), big horizontal capsule faders,
  wheel fine-tuning, English / 中文 UI, opens as a normal (never always-on-top) Edge/Chrome
  app window, single instance, zero idle footprint after you close it.
* **Stdlib-only core**, 70+ offline unit tests, Windows CI.

## Quick start (3 steps)

**1. Install VB-Audio Matrix** from the official page <https://vb-audio.com/Matrix/>
(donationware by VB-Audio Software - it is *not* bundled here). In Matrix, route the
virtual input `VAIO1` to each USB speaker slot (`WIN1`, `WIN2`, ...) and set
**VBMatrix In 1** as the Windows default playback device. Make sure *VBAN* incoming
text commands are enabled (default `127.0.0.1:6980`, stream `Command1`).

**2. Install MultiSpeakerMixer** (Python 3.10+, per-user, no admin):

```powershell
git clone https://github.com/3090568928-hub/MultiSpeakerMixer.git
cd MultiSpeakerMixer
powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun          # preview
powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterStartup # OSD + sync at logon
```

**3. Open the console** - Start menu "MultiSpeakerMixer Console", or `launch_console.cmd`.
Open *Device scan & volume calibration*, press **Scan**, **+ Add** each speaker, **Save
devices.json**. Done - the volume keys now drive all speakers together.

## Volume curve (LUT) calibration

Smart speakers that sync their hardware volume with Windows report a *dB* value for every
position of their own volume control. Recording a few of those pairs gives a curve:

1. Console -> *Device scan & volume calibration* -> pick the speaker in step 2.
2. In the speaker's own app / remote, set the volume to the highlighted percent
   (0, 5, 10 ... 100).
3. Press **Capture current dB**. The row fills in and the cursor moves to the next target.
4. Repeat; at least 2 points, 8-14 is ideal. Use **Probe dB** to audition any level.
5. **Save LUT**. Captures are sorted, duplicates averaged and small non-monotonic noise is
   smoothed (pool-adjacent-violators) before validation.

Same from a terminal: `python -m app.lut_calibrator capture --device left --write`.

Speakers without hardware volume sync simply keep `volume_lut` unset and use the Windows
scalar curve.

## Latency alignment

Different transports lag differently. Play a track with a sharp kick drum, open *Latency
alignment* and drag the slider of whichever speaker sounds **first** until every speaker fuses
into one point. **Normalize** shifts the table so the slowest speaker sits at 0 ms.
**Save to config** persists it; the sync daemon re-applies it after every reboot.

CLI: `python -m app.delay_tuner --set desk=42.5 --normalize --save`.

## Configuration

`config/devices.example.json` is the annotated template; your own `config/devices.json` is
git-ignored and written by the wizard.

| Key | Meaning |
| --- | --- |
| `devices[].id` | `a-z0-9_-`, unique |
| `devices[].match` | case-insensitive regex on the Windows endpoint name (<= 200 chars) |
| `devices[].matrix_slot` | Matrix output slot, e.g. `WIN1` (unique; omit for hardware-only) |
| `devices[].routes` | `[[input_ch, output_ch], ...]` - `[[1,1]]` = left channel to a mono speaker, `[[1,1],[2,2]]` = stereo |
| `devices[].volume_lut` | optional `[[percent, dB], ...]`, strictly increasing percent, non-decreasing dB |
| `devices[].gain_offset_db` | per-speaker trim added to master gain (-30 .. +12) |
| `devices[].delay_ms` | output delay 0 .. 250 ms |
| `devices[].group` | strips with the same group share one fader (e.g. a L/R pair) |
| `matrix.*` | VBAN endpoint (loopback only), virtual input slot, process name |
| `master.*` | master range (`min_db`), volume-key step (`step_db`), default |

Optional profiles: copy `config/profiles.example.json` to `config/profiles.json` and drop
your Matrix XML presets in `config/profiles/` (see the README there).

## Running the pieces

| Command | What |
| --- | --- |
| `launch_console.cmd` / `pythonw launch_console.py` | web console window |
| `python -m app.fluent_volume_osd --daemon` | volume-key takeover + OSD |
| `python -m app.fluent_volume_osd --preview 72 --save osd.png` | render the OSD |
| `python -m app.volume_sync --watch --boot-restart` | keep Matrix in sync, clean engine restart after logon |
| `python -m app.audio_endpoints` | list active playback endpoints |
| `python -m app.fluent_volume_osd --set-default` | make *VBMatrix In* the default output |

Optional native launcher for the OSD daemon (no binaries are shipped - build it yourself):

```bat
%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /target:winexe ^
    /out:VolumeOsdLauncher.exe launcher\VolumeOsdLauncher.cs
```

## Security

* The console binds **127.0.0.1 only**, on a random free port.
* Every API call needs a per-launch random `X-UI-Token` (compared in constant time).
* `Host` allow-list (anti DNS-rebinding), `Origin` and `Sec-Fetch-Site` checks (anti CSRF),
  JSON-only POST bodies capped at 64 KB, strict CSP with a per-launch script nonce,
  `X-Frame-Options: DENY`, `nosniff`, `no-referrer`.
* VBAN text commands are unauthenticated by design, so `matrix.vban_host` must be loopback;
  every command builder validates slot names, channels and paths (no `;` injection).
* Profile XML paths are confined to `config/profiles/` (no `..`, drive, UNC, ADS or reserved
  device names). Config writes are validated first and written atomically.
* Logon tasks are per-user, `RunLevel Limited`; `uninstall.ps1` removes everything
  (`-DryRun` to preview, `-PurgeData` for `%LOCALAPPDATA%\MultiSpeakerMixer`).

## Development

```powershell
python -m unittest discover -s tests -v
```

Tests are offline and hardware-free (fake CoreAudio backend, recording VBAN client, real
loopback HTTP server). Add your own identifiers to the privacy gate with
`$env:MSM_PRIVACY_DENYLIST = "my-pc-name,my-user"` or a git-ignored `.privacy-denylist`.

```
app/
  audio_endpoints.py   CoreAudio COM (enumerate, match, volume, default device)
  config.py            strict config + profiles loader
  console_server.py    loopback API + Chromium app-window launcher
  delay_tuner.py       latency alignment
  fluent_volume_osd.py OSD geometry, renderer, layered window, key daemon
  lut_calibrator.py    LUT math + calibration session/CLI
  profiles.py          Matrix profile hot-switch
  security.py          request gate
  vban.py              VBAN-TEXT packets + safe command builders
  volume_sync.py       master gain engine + sync daemon
ui/index.html          console UI (no build step, no external assets)
tests/                 offline unit tests
```

---

## 中文说明

### 痛点

想让两只智能音箱加一套桌面 USB 音箱**同时**播放电脑声音，常见做法都很别扭：

* **3.5 mm 一分多 / AUX 串联**：USB 供电设备之间**共地电流声**（嗡嗡底噪），线材一团乱；
* **音箱自带 AUX / 无线投送**：几十到几百毫秒**延迟**，几只音箱前后错位、有回声；
* **Windows「立体声混音」/「侦听此设备」**：多一次重采样延迟，不能单独调音量，重启就失效；
* **多个 USB 端点**：Windows 只往**一个**默认设备出声，各音箱音量曲线各不相同，键盘音量键只能动其中一只。

**MultiSpeakerMixer** 负责全数字、全 USB 方案的「控制面」：信号全走 USB（无模拟地回路、无电流声），由
[VB-Audio Matrix](https://vb-audio.com/Matrix/) 在同一个低延迟音频引擎里把一路虚拟输入分发到所有 USB
端点；本项目给这个引擎配上**控制台**：一个总控推子、按统一「体感百分比」联动的单箱硬件推子、0.5 ms
精度的同步延迟对齐、配置热切，以及接管键盘音量键的 Win11 质感音量浮窗。

### 架构

见上方 Mermaid 架构图。两层音量刻意分开：

1. **总控增益**（Matrix 交叉点，数字域、采样级同步）：音量键和总控推子调它，所有音箱锁步联动；
2. **硬件音量**（每只音箱自己的功放，经 CoreAudio）：每只调一次用来配平；校准过的 **LUT** 让不同型号的「40%」听感一致。

### 特性

* **任意数量音箱**，按正则匹配 Windows 端点名（重插、被系统改名成 `2- 扬声器` 也能认）；左右声道一对可绑成一个推子（`group`）。
* **单箱音量 LUT**（百分比 → dB），带精确逆查、采集噪声的保序回归平滑，控制台内置**设备扫描与音量校准向导**。
* **同步延迟对齐**：每路输出 0–250 ms、0.5 ms 步进，一键归一化，写入配置、开机自动恢复。
* **独听 / A-B 对比**，关闭控制台自动恢复全开。
* **Matrix 配置热切**（`config/profiles.json`），自动刷新 XML 里的设备名并一次性重启引擎对齐时钟；`Ctrl+R` 重启音频引擎。
* **Fluent 方案 B 音量浮窗**：32 位预乘 Alpha 分层窗口，4 倍超采样的空心细线喇叭图标、胶囊滑块、平滑淡入淡出、鼠标穿透、不抢焦点；纯 Win32 + Pillow，无 tkinter。
* **精修控制台**：深蓝灰（非纯黑）、大尺寸横向胶囊推子（无中间圆点）、滚轮微调、中英双语界面；以普通（绝不置顶）的 Edge/Chrome 应用窗口打开，单实例，关窗即退、零常驻。
* **核心仅用标准库**，70+ 项离线单测，Windows CI。

### 三步快速开始

1. **安装 VB-Audio Matrix**：到官方页面 <https://vb-audio.com/Matrix/> 下载（VB-Audio Software 的捐赠软件，本仓库**不附带**任何安装包）。在 Matrix 里把虚拟输入 `VAIO1` 路由到各 USB 音箱槽位（`WIN1`、`WIN2`…），并把 **VBMatrix In 1** 设为 Windows 默认播放设备；确认已启用 VBAN 文本命令接收（默认 `127.0.0.1:6980`，流名 `Command1`）。
2. **安装本项目**（Python 3.10+，仅当前用户、无需管理员）：先 `install.ps1 -DryRun` 预览，再 `install.ps1 -RegisterStartup` 注册登录自启（浮窗 + 同步守护）。
3. **打开控制台**：开始菜单「MultiSpeakerMixer Console」或双击 `launch_console.cmd`；展开「设备扫描与音量校准向导」→ **扫描** → 对每只音箱点 **+ 添加** → **保存 devices.json**。之后键盘音量键即可让所有音箱一起变。

### LUT 音量校准教程

能和 Windows 同步硬件音量的智能音箱，在它自己的音量每一档上都会向 Windows 报告一个 dB 值，记录几组即可得到曲线：

1. 控制台 → 校准向导 → 第 2 步选中音箱；
2. 在音箱自己的 App / 遥控器里把音量调到表格高亮的百分比（0、5、10 … 100）；
3. 点 **采集当前 dB**，该行填入数值，光标自动跳到下一档；
4. 重复，至少 2 个点，8–14 个最佳；可用 **试听 dB** 滑块试听任意电平；
5. 点 **保存 LUT**。保存前会自动排序、同档取平均、对轻微不单调的噪声做保序回归平滑，再做严格校验。

命令行等价：`python -m app.lut_calibrator capture --device left --write`。不支持硬件音量同步的音箱，不填 `volume_lut` 即走 Windows 标量曲线。

### 同步延迟

放一首鼓点清晰的歌，展开「同步延迟对齐」，拖动**先响**那只音箱的滑块，直到所有音箱融合成一个点；**归一化**让最慢的音箱为 0 ms；**保存到配置**后，同步守护会在每次开机后自动恢复。

### 安全说明

* 控制台**只绑定 127.0.0.1**，随机端口；所有 API 需每次启动随机生成的 `X-UI-Token`（常量时间比较）；
* `Host` 白名单防 DNS 重绑定，`Origin` / `Sec-Fetch-Site` 校验防 CSRF，POST 只收 JSON 且不超过 64 KB，严格 CSP + 每次启动的脚本 nonce；
* VBAN 文本命令本身无鉴权，因此 `matrix.vban_host` 强制回环地址；所有命令构造函数都校验槽位名、声道号和路径，杜绝 `;` 注入；
* 配置文件里的 Matrix XML 路径被限制在 `config/profiles/` 内（拒绝 `..`、盘符、UNC、NTFS 数据流和保留设备名）；配置先校验后原子写入；
* 登录计划任务按当前用户、`RunLevel Limited` 注册；`uninstall.ps1` 可完整移除（`-DryRun` 预览，`-PurgeData` 清理 `%LOCALAPPDATA%\MultiSpeakerMixer`）。

### 第三方声明

VB-Audio Matrix、VBAN 是 VB-Audio Software 的产品与协议，请从其官网获取并遵守其许可；本仓库只包含与之通信的开源代码，不包含任何第三方二进制。

## License

MIT - see [LICENSE](LICENSE).
