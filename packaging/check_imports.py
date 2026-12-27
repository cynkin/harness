"""Check the frozen server against the source: every library the server's code imports, also inside
functions, must be neither excluded by the spec nor missing from the build.

    python packaging/check_imports.py            # source only: excluded or not installed
    python packaging/check_imports.py --frozen   # also runs dist/cuse-server/cuse-server.exe --selftest

Run by packaging/build_server.ps1 after each build; a failure fails the build. An import inside a
try that catches ImportError (or Exception) is optional and is not required. Modules the spec
leaves out on purpose (the window, the panel) are not walked.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "packaging" / "cuse-server.spec"
EXE = ROOT / "dist" / "cuse-server" / "cuse-server.exe"
PACKAGES = ("cuse", "agent", "cuse_keys")
OPTIONAL = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}


# Platform-specific backends are selected before import, sometimes in a different
# module. Restrict the exceptions to the audited module/dependency pairs. For
# example, a stray unconditional winreg import in a shared module must still fail.
WINDOWS_BACKENDS = {
    "msvcrt": {"cuse.code", "cuse.sandbox.windows", "cuse.tools.own_control"},
    "_winapi": {"cuse.elevated", "cuse.island"},
    "winreg": {"cuse.keys_install"},
    "pythoncom": {"cuse.tools.office"},
    "win32com": {"cuse.tools.office"},
    "comtypes": {"agent.native.msaa", "agent.native.window"},
    "winocr": {"agent.native.ocr"},
    "uiautomation": {"agent.investigate.collect", "agent.native.bulk", "agent.native.control_tree",
                     "agent.native.posted", "agent.native.sight", "agent.native.window", "agent.primitives",
                     "agent.web.everyday", "agent.web.tab", "cuse.tools.app"},
}


def excludes() -> list[str]:
    m = re.search(r"excludes\s*=\s*\[(.*?)\]", SPEC.read_text(encoding="utf-8"), re.S)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def excluded(name: str, ex: list[str]) -> str:
    return next((e for e in ex if name == e or name.startswith(e + ".")), "")


def module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def active(test: ast.AST) -> bool | None:
    """Resolve only literal comparisons with known runtime attributes. Never eval source."""
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return None
    attr = test.left
    if not isinstance(attr, ast.Attribute) or not isinstance(attr.value, ast.Name):
        return None
    actual = {("sys", "version_info"): sys.version_info, ("sys", "platform"): sys.platform,
              ("os", "name"): os.name}.get((attr.value.id, attr.attr))
    if actual is None:
        return None
    import operator
    compare = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
               ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}.get(type(test.ops[0]))
    try:
        return compare(actual, ast.literal_eval(test.comparators[0])) if compare else None
    except (ValueError, TypeError):
        return None


def optional(node: ast.AST, parents: dict) -> bool:
    """Inside a try whose handlers catch ImportError or wider."""
    while node in parents:
        node, child = parents[node], node
        if isinstance(node, ast.If):
            known = active(node.test)
            if known is not None and (child in node.body and not known or child in node.orelse and known):
                return True
        if isinstance(node, ast.ExceptHandler):    # the fallback import of a try (tomli for tomllib)
            return True
        if isinstance(node, ast.Try) and child in node.body:
            for h in node.handlers:
                names = []
                if h.type is None:
                    return True
                for t in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]):
                    names.append(getattr(t, "id", getattr(t, "attr", "")))
                if OPTIONAL & set(names):
                    return True
    return False


def imports(path: Path) -> list[tuple[str, bool, int]]:
    """(module, optional, line) for every import in the file, at any depth."""
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    here = module_name(path).split(".")
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(a.name, optional(node, parents), node.lineno) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:            # relative: inside the project
                base = here[: len(here) - node.level + (1 if path.name == "__init__.py" else 0)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            opt = optional(node, parents)
            out.append((mod, opt, node.lineno))
            # `from agent import panel` names a module too: check agent.panel as well.
            if mod.split(".")[0] in PACKAGES:
                out += [(f"{mod}.{a.name}", opt, node.lineno) for a in node.names if a.name != "*"]
    return out


def check_source() -> tuple[list[str], list[str]]:
    """Problems, and the external modules the server needs (for the frozen self-test)."""
    ex = excludes()
    problems, needed = [], set()
    for pkg in PACKAGES:
        for path in sorted((ROOT / pkg).rglob("*.py")):
            mod = module_name(path)
            if excluded(mod, ex) or "__pycache__" in path.parts:
                continue
            for name, opt, line in imports(path):
                if not name:
                    continue
                where = f"{path.relative_to(ROOT)}:{line}"
                if name.split(".")[0] in PACKAGES:
                    hit = excluded(name, ex)
                    if hit and not opt:
                        problems.append(f"{where} imports {name}, which the spec excludes ({hit!r})")
                    continue
                hit = excluded(name, ex)
                if hit and not opt:
                    problems.append(f"{where} imports {name}, which the spec excludes ({hit!r})")
                    continue
                if opt or name == "__future__":
                    continue
                if sys.platform != "win32" and mod in WINDOWS_BACKENDS.get(name.split(".")[0], ()):
                    continue
                if importlib.util.find_spec(name.split(".")[0]) is None:
                    problems.append(f"{where} imports {name}, which is not installed")
                    continue
                needed.add(name)
    return problems, sorted(needed)


def check_frozen(needed: list[str]) -> list[str]:
    if not EXE.exists():
        return [f"no build at {EXE}"]
    env = {**os.environ, "CUSE_SELFTEST_MODULES": ",".join(needed)}
    done = subprocess.run([str(EXE), "--selftest"], capture_output=True, text=True, env=env, timeout=600)
    out = (done.stdout or "") + (done.stderr or "")
    print(out.strip().splitlines()[-1] if out.strip() else "(no output)")
    if not done.returncode:
        return []
    failures = [line for line in out.splitlines() if line.startswith("FAILED")]
    return failures or [f"frozen self-test exited {done.returncode}"]


def main() -> int:
    problems, needed = check_source()
    if "--frozen" in sys.argv[1:] and not problems:
        problems += check_frozen(needed)
    for p in problems:
        print("CHECK FAILED:", p)
    print(f"check_imports: {len(needed)} libraries the server imports, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
