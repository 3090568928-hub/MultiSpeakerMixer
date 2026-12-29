# 多 USB 音箱零延迟混音控制台（MultiSpeakerMixer）

> 配合 VB-Audio Matrix 实现多只 USB 音箱锁步总控、LUT 响度校准与延迟对齐。

[![CI](https://github.com/3090568928-hub/MultiSpeakerMixer/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/MultiSpeakerMixer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

## 核心能力

- **全数字双层音量控制**：经 [VB-Audio Matrix](https://vb-audio.com/Matrix/)（需另行从官网安装）同步数字总控增益（采样级锁步联动），并通过 CoreAudio 独立调节各 USB 音箱硬件音量，消除模拟共地底噪。
- **单箱 LUT 响度校准**：支持百分比到 dB 的映射表、精确逆查及保序回归平滑（pool-adjacent-violators），内置扫描向导与命令行校准工具（`app.lut_calibrator`）。
- **0.5 ms 精度延迟对齐与独听**：逐路调节 `0–250 ms` 输出延迟、一键归一化并开机自动恢复；支持单轨 Solo / A-B 对比与 Matrix 配置热切（`config/profiles.json`）。
- **无焦点分层音量浮窗与深蓝灰控制台**：纯 Win32 + Pillow 实现 32 位预乘 Alpha、4 倍超采样、鼠标穿透的 Fluent 音量浮窗，无 tkinter 依赖；控制台关窗即退、零常驻。

## 快速开始

先从 [VB-Audio Matrix](https://vb-audio.com/Matrix/) 官网安装引擎（本仓库不含任何第三方二进制），将虚拟输入 `VAIO1` 路由至各 USB 音箱槽位，启用 VBAN 文本命令（默认 `127.0.0.1:6980`）：

```powershell
git clone https://github.com/3090568928-hub/MultiSpeakerMixer.git
cd MultiSpeakerMixer

# 预览安装与注册用户级登录自启（浮窗 + 同步守护）
powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterStartup

# 打开控制台或执行命令行校准与延迟对齐
.\launch_console.cmd
python -m app.lut_calibrator capture --device left --write
python -m app.delay_tuner --set desk=42.5 --normalize --save
python -m app.volume_sync --watch --boot-restart
```

## 设计原则与安全边界

- **严格回环鉴权**：控制台仅绑定 `127.0.0.1` 随机端口，强制校验随机 `X-UI-Token`、`Host` 白名单、`Origin` / `Sec-Fetch-Site` 与严格 CSP（含脚本 nonce）。
- **VBAN 注入防护**：`matrix.vban_host` 限定本机回环，全部命令构造器严格校验槽位名、声道号与路径，杜绝 `;` 注入。
- **配置隔离与原子写入**：Matrix XML 路径限定在 `config/profiles/` 内（拦截 `..`、盘符、UNC、ADS 与保留名），配置先校验再原子写入；计划任务仅按当前用户 `RunLevel Limited` 注册。
- **第三方声明**：VB-Audio Matrix 与 VBAN 为 VB-Audio Software 产品，请遵循其官方许可。

---

<details>
<summary>English Documentation</summary>

# MultiSpeakerMixer

**Zero-latency mixing console for many USB speakers on one Windows PC.**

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

## License

MIT - see [LICENSE](LICENSE).

</details>
