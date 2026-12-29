# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-29

First public release.

### Added
- Web console (`launch_console.py` / `launch_console.cmd`): loopback-only JSON API, deep
  slate-blue UI with large horizontal capsule faders, master + per-strip faders, linked L/R
  groups, solo / A-B listening, Matrix profile hot-switch, `Ctrl+R` audio-engine restart,
  English / Chinese UI, single-instance normal (non-topmost) Chromium app window.
- Device scan & volume calibration wizard: endpoint scan, one-click device creation,
  per-speaker percent -> dB LUT capture, probe level, save `config/devices.json` or export JSON.
- `app/lut_calibrator.py`: monotonic piecewise-linear LUT with exact inverse, isotonic
  smoothing of noisy captures, interactive CLI capture.
- `app/delay_tuner.py`: per-output latency alignment (0-250 ms, 0.5 ms grid), normalize,
  Matrix XML delay parser, CLI.
- `app/volume_sync.py`: shared master-gain state engine, solo/mute/offset planning, watch
  daemon with optional clean engine restart after logon.
- `app/fluent_volume_osd.py`: Win11 Fluent "Option B" OSD (32-bit premultiplied-alpha layered
  window, 4x supersampled hollow thin-line speaker glyph, capsule thumb, smooth fades) and the
  volume-key takeover daemon; pure geometry contract for tests.
- `app/audio_endpoints.py`: CoreAudio endpoint enumeration, regex matching, volume (scalar or
  LUT, clamped to the device dB range), default-device query/set; import-safe on any OS.
- `app/security.py`: Host allow-list, Origin / Sec-Fetch-Site CSRF checks, constant-time token
  comparison, JSON-only bodies with size cap; strict CSP with per-launch nonce.
- `config/devices.example.json`, `config/profiles.example.json` with strict validation and
  traversal-safe profile paths.
- `install.ps1` / `uninstall.ps1` (per-user, `-DryRun`, optional logon tasks).
- `launcher/VolumeOsdLauncher.cs` (build-it-yourself native launcher, no binaries shipped).
- Offline unit test suite (LUT, config, matching, VBAN builders, gain engine, delays,
  console API security + behaviour, OSD geometry, privacy gate) and Windows CI.
