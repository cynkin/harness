"""The frozen server's entry: `cuse.app` with --no-window always on (the Tauri shell is the window).

The shipped skills are copied into a new home by the server itself (cuse.app.store.ensure_home,
seed_skills); the terminal path below calls the same function. Existing files are never touched."""
import site
import sys
from pathlib import Path

# The do-nothing program behind a UAC prompt (keys_install.windows_prompt): passing the prompt is
# the point, so it ends at once with 0, before anything else loads.
if sys.argv[1:2] == ["--uac-ok"]:
    sys.exit(0)

# The release build compiles only cuse/ and agent/; third-party libraries ship as bytecode in
# site-packages beside the binary (packaging/site_bundle.py). addsitedir also runs their .pth
# files (pywin32 puts its DLL folder and win32/ on the path that way).
_bundled_site = Path(__file__).resolve().parent / "site-packages"
if "__compiled__" in globals():
    # Like a PyInstaller build: libraries that look at sys.frozen (python-dotenv's find_dotenv
    # walks the stack for a .py file otherwise and asserts) and cuse's own checks treat it as built.
    sys.frozen = True
    if _bundled_site.is_dir():
        site.addsitedir(str(_bundled_site))
        # pywin32 under sys.frozen looks for pywintypes314.dll on sys.path, not its own folder.
        sys.path.append(str(_bundled_site / "pywin32_system32"))


# Which edition this build is (packaging/check_edition.py): a release has to say "public".
if sys.argv[1:] == ["--edition"]:
    from cuse import bot_checks
    print("private" if bot_checks.AVAILABLE or hasattr(bot_checks, "PROMPT") else "public")
    sys.exit(0)


def seed_skills() -> None:
    from cuse.app import store
    store.seed_skills()


# Libraries cuse/ and agent/ import inside functions: a trimmed build must still have them.
# packaging/check_imports.py passes the full list, read from the source, in CUSE_SELFTEST_MODULES.
LAZY = ("mcp", "prompt_toolkit", "psutil", "pypdf", "rich", "winocr", "winrt", "PIL.ImageGrab",
        "websockets", "requests", "uiautomation", "comtypes.client",
        "cuse.app.relay_client", "cryptography")   # imported inside server.serve(): seal.py needs cryptography

# Under the GPL (THIRD_PARTY_NOTICES.md): pyautogui asks for them and works without. No build may hold them.
NOT_SHIPPED = ("mouseinfo", "pymsgbox")


def wrongly_shipped() -> list[str]:
    """The NOT_SHIPPED packages this build holds all the same. A run from source may have them installed."""
    from importlib.util import find_spec
    if not getattr(sys, "frozen", False):
        return []
    for name in NOT_SHIPPED:
        sys.modules.pop(name, None)          # agent/primitives.py blocks them, which would hide one
    return [name for name in NOT_SHIPPED if find_spec(name)]


def selftest() -> int:
    """--selftest (hidden): import cuse.loop, every tool module and the lazily imported
    libraries; print what failed; non-zero if anything did."""
    import importlib
    import cuse.loop  # noqa: F401
    from cuse.tools import registry
    registry.load()
    failed = dict(registry.failed)
    import os
    extra = [n for n in os.getenv("CUSE_SELFTEST_MODULES", "").split(",") if n]
    names = list(dict.fromkeys([*LAZY, *extra]))
    for name in names:
        try:
            importlib.import_module(name)
        except Exception as e:  # noqa: BLE001 - report every kind of failure
            failed[name] = f"{type(e).__name__}: {e}"
    failed.update({name: "under the GPL, may not be shipped" for name in wrongly_shipped()})
    for name, why in failed.items():
        print(f"FAILED {name}: {why}")
    print(f"selftest: {len(registry.MODULES)} tool modules, {len(names)} libraries, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    if sys.argv[1:2] == ["--keys-install"]:  # the key service's elevated step (keys_install.converse)
        from cuse import keys_install
        sys.exit(keys_install.main(sys.argv[2:]))
    # `cuse-cli.exe cli [args]` (or cuse-server.exe cli): the terminal interface and every
    # subcommand, the program behind the pip, uv and winget `cuse` command (docs/designs/packages.md).
    # cuse-cli.exe is cuse-server.exe with the console subsystem (packaging/make_cli_exe.py), so
    # stdin, stdout, pipes and the exit code are the terminal's own.
    if sys.argv[1:2] == ["cli"]:
        # Programs cuse starts later (a scheduled task, the administrator helper) must be the window-less server, not the console copy.
        _me = Path(sys.executable)
        if _me.name.lower() == "cuse-cli.exe" and _me.with_name("cuse-server.exe").is_file():
            sys.executable = str(_me.with_name("cuse-server.exe"))
        try:
            seed_skills()
        except OSError:
            pass
        from cuse.cli import main as cli_main
        sys.exit(cli_main(sys.argv[2:]))
    # The installed app is also what a scheduled task runs (cuse.schedule.launcher), and what
    # the administrator helper starts as (cuse.elevated.Helper.start); neither opens a window.
    if sys.argv[1:2] == ["run-scheduled"]:
        from cuse.cli import main as cli_main
        sys.exit(cli_main(sys.argv[1:]))
    if sys.argv[1:2] == ["--elevated-helper"] and len(sys.argv) == 5:
        from cuse import elevated
        if not elevated.ENABLED:
            sys.exit(1)
        sys.exit(elevated.serve(sys.argv[2], sys.argv[3], int(sys.argv[4])))
    if sys.argv[1:2] == ["--elevated-device-worker"] and len(sys.argv) == 4:
        from cuse import elevated            # started by the helper only (computer-use-next.md 4)
        if not elevated.ENABLED:
            sys.exit(1)
        sys.exit(elevated.device_worker(sys.argv[2], int(sys.argv[3])))
    args = [a for a in sys.argv[1:] if a != "--no-window"]   # the server seeds skills (ensure_home)
    from cuse.app.__main__ import main
    sys.exit(main(["--no-window", *args]))
