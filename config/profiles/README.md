# Matrix profiles (optional)

Put your own VB-Audio Matrix presets here, then list them in `config/profiles.json`
(copy `config/profiles.example.json`). The `*.xml` files in this folder are git-ignored on
purpose: they contain the friendly names of *your* audio endpoints.

How to create one:

1. Route everything the way you like in VB-Audio Matrix
   (virtual input `VAIO1` -> `WIN1` / `WIN2` / `WIN3` ...).
2. Matrix menu -> **Save Settings** -> save as e.g. `all-speakers.xml` into this folder.
3. Reference it from `profiles.json` with a path relative to this folder (no `..`, no
   absolute paths - the loader rejects anything that escapes this directory).

When you switch profiles from the console, MultiSpeakerMixer refreshes the endpoint names
inside the XML (Windows sometimes renames re-plugged USB devices), loads it with
`Command.Load`, re-applies master gain + delays and restarts the audio engine once so every
USB clock starts together.
