# PyInstaller spec: the cuse app server, frozen as a one-folder build for the Tauri shell.
# Build with packaging/build_server.ps1 (it runs from the repo root). Output: dist/cuse-server/.
# The frozen server always runs as `--no-window`: the window is the Tauri shell's job.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent

datas = [
    (str(ROOT / "cuse" / "app" / "ui"), "cuse/app/ui"),
    (str(ROOT / "cuse" / "app" / "pick_folder.ps1"), "cuse/app"),   # the folder dialog (server._pick_folder)
    # No cuse.toml or policy.toml: a new home gets cuse.app.store's defaults, never the repo's own.
    (str(ROOT / "cuse" / "sandbox" / "site"), "cuse/sandbox/site"),   # run_code's client and sitecustomize
    (str(ROOT / "plugins" / "defaults"), "plugins/defaults"),   # cuse.plugins.DEFAULTS: the shipped plugins
    (str(ROOT / "mobile"), "mobile"),                           # the phone app, served by cuse/app/remote.py
]
datas += [(str(p), "agent/web") for p in (ROOT / "agent" / "web").glob("*.js")]
# The shipped skills, without proposals a run left for review (skills/_proposed).
datas += [(str(p), str(Path("defaults/skills") / p.parent.relative_to(ROOT / "skills")))
          for p in (ROOT / "skills").rglob("*") if p.is_file() and "_proposed" not in p.parts]
datas += collect_data_files("uiautomation")        # its UIAutomationCore helper DLLs
datas += collect_data_files("winocr")

hidden = (collect_submodules("cuse") + collect_submodules("agent") + collect_submodules("cuse_keys")
          + collect_submodules("uiautomation") + collect_submodules("winocr")
          + collect_submodules("comtypes") + ["winrt"]
          + ["nacl", "nacl.bindings", "argon2", "argon2.low_level"])   # the phone remote (cuse/app/seal.py, devices.py): imported only when present
hidden = [m for m in hidden if not m.startswith(("cuse.app.window", "agent.panel.window", "agent.panel.__main__", "tests"))]

excludes = ["webview", "pywebview", "laya", "torch", "langgraph", "pytest", "_pytest",
            "tkinter", "matplotlib", "IPython", "jupyter", "notebook", "legacy", "tests",
            "cuse.app.window", "agent.panel.window", "agent.panel.__main__",
            "mouseinfo", "pymsgbox",   # under the GPL; pyautogui works without them (THIRD_PARTY_NOTICES.md)
            "cuse.app.ui.dev"]   # the UI mock server and reference page: development only

a = Analysis(
    [str(ROOT / "packaging" / "server_entry.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hidden,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="cuse-server",
    console=False,            # no console window; stdout/stderr are pipes from the shell
    upx=False,
    icon=str(ROOT / "desktop" / "src-tauri" / "icons" / "icon.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="cuse-server", upx=False)
