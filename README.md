# Blockyroids (desktop build)

This repository contains the native pygame-ce port of Blockyroids.

The game still loads sprites/sounds from the Construct2 export assets in `webroot/`.

## Run from source

```powershell
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./.venv/Scripts/python.exe app.py
```

`app.py` launches the same native game as `native/Blockyroids.py`.
## Build the standalone EXE (native port)

```powershell
./build_native.ps1
```

Output will be at `dist/BlockyroidsNative.exe`.

Note: `build/` and `dist/` are generated output folders and are safe to delete at any time.


## Saves (high scores)

High scores are stored as `highscores.json`:
- **Built EXE**: next to the executable.
- **Run from source**: next to the project folder (same level as `webroot/`).

## Required project files

For the native build, these are required inputs:
- `native/` (game code)
- `webroot/` (Construct2 exported assets, including `data.js` and `media/`)
- `RobotikaPixelGreek-nAWJR.otf` (font)
- `requirements.txt`, `build_native.ps1` (build script)

### Notes
The build is a PyInstaller one-file Windows executable.
