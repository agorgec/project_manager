# Project Launcher

Houdini project launcher and USD (Shot Builder) pipeline tools: create jobs,
shots, sequences, assets and sets, open Houdini on a task with the right
environment, and track USD publishes.

- `python3.11libs/launcher`: the launcher (PyQt6), started with `python3.11libs/main.py`
- `python3.11libs/hio`: HIO save/load panel and Houdini-side tools (Shot Builder sync, publish records, thumbnails)
- `python3.11libs/utils`: job settings, Shot Builder config, publish store
- `scripts/lop`: OnCreated scripts for Shot Output / Component Output
- `toolbar`: the Project Launcher shelf (Publish All Component Outputs, Set Up PDG Split)
- `ui`: Qt Designer files, theme, icons and fonts

See [docs/FEATURES.md](docs/FEATURES.md) for the full feature list.
