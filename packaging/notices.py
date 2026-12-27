"""Write THIRD_PARTY_NOTICES.md: what cuse ships of other people's work, and under which licence.

    python packaging/notices.py [--cache <folder>]

Run it after a change of the Python dependencies, of desktop/src-tauri/Cargo.lock, or of a vendored
file; tests/harness/test_third_party.py fails when a shipped Python package is not named. The Python
packages are those the release copies (site_bundle.py). The Rust crates are those of the lock files
that a Windows build uses; their sources are fetched from crates.io and checked against the lock."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import io
import re
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "THIRD_PARTY_NOTICES.md"
SHELLS = ("desktop/src-tauri", "desktop/confirm")
LICENCE_FILE = re.compile(r"(licen[cs]e|copying|notice|copyright|unlicense)", re.I)
# Python packages the release compiles in, or only the fast build (cuse-server.spec) carries.
ALSO = ("argon2-cffi", "argon2-cffi-bindings", "attrs", "lxml", "numpy", "packaging", "pypdfium2", "python-docx", "setuptools")
# What a Windows build answers to the names in a cfg(...) of a Cargo.toml.
TRUE = {"windows", 'target_os = "windows"', 'target_family = "windows"', 'target_arch = "x86_64"',
        'target_env = "msvc"', 'target_pointer_width = "64"', 'target_endian = "little"', "panic = \"abort\""}

HEAD = """# Third-party notices

cuse itself is under the MIT licence ([LICENSE](LICENSE)). It ships the work below, each under its own
licence. This file is written by `packaging/notices.py`; do not edit it by hand.

pyautogui can also use MouseInfo and PyMsgBox. cuse does not ship or load them.

## Parts of the program

| Name | Used for | Licence |
|---|---|---|
| [Python](https://www.python.org), with the libraries its Windows build carries (OpenSSL, SQLite, libffi and others) | runs cuse's server | PSF-2.0; text below |
| [Nuitka](https://nuitka.net) | compiled the server; its run-time code is in it | Apache-2.0, with an exception for compiled programs |
| [Tauri](https://tauri.app) and Microsoft's WebView2 loader | the app's window | under "Rust crates"; the loader: Microsoft's WebView2 SDK licence |
| [.NET and WPF](https://github.com/dotnet) | the island, `island/` in the server folder, in builds that carry it (0.3.1 does not) | MIT; Copyright (c) .NET Foundation and Contributors |
| Microsoft Visual C++ runtime | the compiled parts | Microsoft's terms for redistributable files |
| [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) | font | OFL-1.1; `OFL*.txt` beside the font, in `cuse/app/ui/fonts` and `island/fonts` |
| [Silkscreen](https://github.com/googlefonts/silkscreen) | font | OFL-1.1; `OFL-Silkscreen.txt` beside the font |
| [pdf.js](https://github.com/mozilla/pdf.js) by Mozilla, with the fonts, character maps and picture decoders it carries | shows PDF files | Apache-2.0; its parts BSD and MIT; texts below |
| [noble-ciphers](https://github.com/paulmillr/noble-ciphers) | encryption for the phone link | MIT; text below |
| [QRCode for JavaScript](https://github.com/kazuhikoarase/qrcode-generator), as vendored by [qrcode-terminal](https://github.com/gtanner/qrcode-terminal) | the pairing code | MIT; Copyright (c) 2009 Kazuhiko Arase. qrcode-terminal: Apache-2.0 |
"""
ADAPTED = """[Freefall](https://github.com/walidboulanouar/freefall) (MIT): ideas from it were written again in cuse's own style in
December 2026 (`internal notes`). These pieces follow its code or its word tables closely; its licence is
under "Licence texts".

- `cuse/risk_words.py`: the offline risk-word tables in several languages, the Hinglish verbs and
  their "don't" forms, the bin words, the back-out button names, the lookalike-letter table and
  the four readings of a label (Freefall `src/freefall/decide/local.py`).
- `cuse/gate.py`, the Windows de-obfuscation of a shell line (`_hidden_readings`): cmd caret and
  PowerShell backtick escapes, quote splitting, names built from strings, and the encoded-command
  switch in every shortened form (Freefall `src/freefall/safety/gate.py`,
  `normalize_windows_for_deny` and `_PS_ENCODED`).
- `cuse/tools/screen.py`, the caret and spinner shapes of the settle (`CARET_PX`, `SPINNER_SHARE`,
  `SPINNER_REPEATS`, `_small_square`) (Freefall `src/freefall/brain/settle.py`).
- `cuse/read_proof.py`, the conditions under which a window's reads prove a finish (Freefall
  `src/freefall/brain/table_proof.py`, `prove`), rewritten for cuse's app reads.
"""
MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
"""


# ---- Python ---------------------------------------------------------------------------------------

def python_licence(meta) -> str:
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    named = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License :: OSI Approved :: ")]
    first = (meta.get("License") or "").strip().split("\n")[0]
    return ", ".join(named) or first or "see its licence file"


def licence_text(name: str) -> str:
    """For a package that is compiled in, so that its own licence file does not come along."""
    dist = md.distribution(name)
    return "\n\n".join(Path(dist.locate_file(f)).read_text(encoding="utf-8") for f in dist.files if LICENCE_FILE.match(f.name))


def installed(name: str) -> bool:
    return any(True for _ in md.distributions(name=name))


def python_rows() -> list[str]:
    sys.path.insert(0, str(ROOT))
    import site_bundle
    site_bundle.load_everything()
    rows = []
    for name in sorted({*site_bundle.needed_dists(), *(n for n in ALSO if installed(n))}):
        meta = md.metadata(name)
        rows.append(f"| {meta['Name']} | {python_licence(meta).replace('|', '/')} | https://pypi.org/project/{meta['Name']}/ |")
    return rows


# ---- Rust -----------------------------------------------------------------------------------------

def holds(cfg: str) -> bool:
    """Is this target of a Cargo.toml, "cfg(...)" or a triple, a 64-bit Windows with MSVC?"""
    if not cfg.startswith("cfg("):
        return cfg == "x86_64-pc-windows-msvc"
    words = re.findall(r'[a-z_]+\s*=\s*"[^"]*"|[a-z_]+|[(),]', cfg[4:-1])

    def one(i: int) -> tuple[bool, int]:
        word = re.sub(r"\s*=\s*", " = ", words[i])
        if word in ("all", "any", "not") and words[i + 1:i + 2] == ["("]:
            got, i = [], i + 2
            while words[i] != ")":
                if words[i] == ",":
                    i += 1
                    continue
                value, i = one(i)
                got.append(value)
            return {"all": all(got), "any": any(got), "not": not any(got)}[word], i + 1
        return word in TRUE, i + 1
    return one(0)[0]


def fetch(crate: dict, cache: Path) -> bytes:
    path = cache / f"{crate['name']}-{crate['version']}.crate"
    if not path.is_file():
        url = f"https://static.crates.io/crates/{crate['name']}/{path.name}"
        request = urllib.request.Request(url, headers={"User-Agent": "third-party-notices"})
        with urllib.request.urlopen(request, timeout=60) as r:
            path.write_bytes(r.read())
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != crate["checksum"]:
        raise SystemExit(f"{path.name} is not the file the lock names")
    return data


def opened(crate: dict, cache: Path) -> dict:
    """The crate's manifest and licence texts, read in memory: nothing is unpacked."""
    texts, manifest = {}, {}
    with tarfile.open(fileobj=io.BytesIO(fetch(crate, cache)), mode="r:gz") as tar:
        for member in tar:
            parts = member.name.split("/")
            if len(parts) != 2 or not member.isfile():
                continue
            if parts[1] == "Cargo.toml":
                manifest = tomllib.loads(tar.extractfile(member).read().decode("utf-8"))
            elif LICENCE_FILE.match(parts[1]):
                texts[parts[1]] = tar.extractfile(member).read().decode("utf-8", "replace")
    return {"manifest": manifest, "texts": texts}


def wanted(manifest: dict) -> set[str]:
    """The crates a Windows build of this manifest links or runs as a macro: no build or test ones."""
    tables = [manifest.get("dependencies") or {}]
    tables += [t.get("dependencies") or {} for cfg, t in (manifest.get("target") or {}).items() if holds(cfg)]
    return {(spec.get("package") if isinstance(spec, dict) else None) or name for t in tables for name, spec in t.items()}


def crates(cache: Path) -> list[dict]:
    found = {}
    for shell in SHELLS:
        lock = ROOT / shell / "Cargo.lock"
        if not lock.is_file():
            continue
        packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
        named: dict[str, list[dict]] = {}
        for p in packages:
            named.setdefault(p["name"], []).append(p)
        outside = [p for p in packages if "checksum" in p]
        with ThreadPoolExecutor(12) as pool:
            for p, inside in zip(outside, pool.map(lambda p: opened(p, cache), outside)):
                p.update(inside)
        todo, seen = [p for p in packages if "checksum" not in p], set()
        for p in todo:
            p["manifest"] = tomllib.loads((ROOT / shell / "Cargo.toml").read_text(encoding="utf-8"))
        while todo:
            p = todo.pop()
            use = wanted(p["manifest"])
            for line in p.get("dependencies") or []:         # "name" or "name version"
                name, _, version = line.partition(" ")
                if name not in use:
                    continue
                for q in named[name]:
                    key = (name, q["version"])
                    if (not version or version.split(" ")[0] == q["version"]) and key not in seen:
                        seen.add(key)
                        todo.append(q)
                        if "checksum" in q:
                            found[key] = q
    return [found[k] for k in sorted(found)]


def crate_licence(crate: dict) -> str:
    said = crate["manifest"]["package"]
    return said.get("license") or f"see {said.get('license-file', 'its source')}"


def pdfjs_texts() -> list[str]:
    """The licence of pdf.js and those of what comes with it, each under the name of its file."""
    folder = ROOT / "cuse/app/ui/vendor/pdfjs"
    out = ["### pdf.js\n", block((folder / "LICENSE").read_text(encoding="utf-8"))]
    for path in sorted(folder.glob("*/LICENSE*")):
        out += [f"### pdf.js: {path.relative_to(folder).as_posix()}\n", block(path.read_text(encoding="utf-8"))]
    return out


# ---- the file --------------------------------------------------------------------------------------

def block(text: str) -> str:
    text = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").strip("\n\f ").split("\n"))
    return f"~~~~text\n{text}\n~~~~\n"


def main() -> int:
    ask = argparse.ArgumentParser()
    ask.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "cuse-crates")
    cache = ask.parse_args().cache
    cache.mkdir(parents=True, exist_ok=True)
    rust = crates(cache)
    parts = [HEAD, "## Code adapted from other projects\n", ADAPTED, "## Python packages\n",
             "The installed app keeps each package's own licence files in `server/site-packages/<name>.dist-info`.\n",
             "| Name | Licence | Source |\n|---|---|---|\n" + "\n".join(python_rows()) + "\n",
             "## Rust crates\n",
             "In the app's window (`cuse.exe`) and the small programs behind its Windows prompts. A few may be named that a\n"
             "build leaves out. The source of each, also of those under MPL-2.0: `https://crates.io/crates/<name>/<version>`.\n",
             "| Name | Version | Licence |\n|---|---|---|\n"
             + "\n".join(f"| {c['name']} | {c['version']} | {crate_licence(c)} |" for c in rust) + "\n",
             "## Licence texts\n",
             "### QRCode for JavaScript\n", block("Copyright (c) 2009 Kazuhiko Arase\n\n" + MIT),
             "### Freefall\n", block("Copyright (c) 2026 Freefall contributors\n\n" + MIT),
             "### noble-ciphers\n", block((ROOT / "cuse/app/ui/vendor/noble-ciphers/LICENSE").read_text(encoding="utf-8")),
             *pdfjs_texts(),
             "### argon2-cffi\n", block(licence_text("argon2-cffi")),
             "### argon2-cffi-bindings\n", block(licence_text("argon2-cffi-bindings")),
             "### Python\n", block((Path(sys.base_prefix) / "LICENSE.txt").read_text(encoding="utf-8"))]
    same: dict[str, list[str]] = {}
    for c in rust:
        for text in c["texts"].values():
            names = same.setdefault(block(text), [])
            if c["name"] not in names:
                names.append(c["name"])
    for text, names in same.items():
        parts += [f"### {', '.join(names)}\n", text]
    OUT.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    print(f"{OUT.name}: {len(rust)} crates, {len(same)} licence texts, {OUT.stat().st_size // 1024} KB")
    print("crates without a licence file:", ", ".join(c["name"] for c in rust if not c["texts"]) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
