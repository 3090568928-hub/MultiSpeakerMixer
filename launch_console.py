# -*- coding: utf-8 -*-
"""Double-click entry point for the MultiSpeakerMixer web console.

Run with ``pythonw launch_console.py`` (no console window) or use ``launch_console.cmd``.
A second launch focuses the already open console window instead of starting another one.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.console_server import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
