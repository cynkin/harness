"""The whole test suite in parts that run side by side.

    python scripts/test_shards.py [parts, default half the cores] [--save-times] [extra pytest arguments]

Test files are dealt into small batches of about equal time (tests/times.json, measured by a run with
`--save-times`; a file not in it is judged by its size). The longest batches start first, and a part
that is free takes the next one, so one slow file does not hold up the end. Each batch is its own
pytest process, started with `-m pytest` so a worktree tests its own code. A file that fails in a
batch is run again at once, and if it fails again, once more quite alone at the end; only that last one
counts as a failure. One that went away is reported as "only in parallel", never hidden. Whole runs on one PC, from any checkout, take
turns: side by side both are slower, and tests that measure time fail. Exit code 0 only when nothing failed alone and nothing failed to be collected.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMES = ROOT / "tests" / "times.json"
BATCHES = 5         # for each part: small enough to even out the end, few enough that start-up (1 to 2 s) stays cheap
NOTHING_RAN = 5     # pytest's exit code when every test of a batch was left out


def deal(files, parts):
    """`files` ((name, size) pairs) split into at most `parts` lists of about equal total size."""
    bins = [[0, []] for _ in range(max(1, parts))]
    for name, size in sorted(files, key=lambda f: (-f[1], f[0])):
        smallest = min(bins, key=lambda b: b[0])
        smallest[0] += size
        smallest[1].append(name)
    return [names for _, names in bins if names]


def weigh(files, times):
    """`files` ((name, size) pairs) with seconds in place of sizes. A file never measured counts at the
    others' seconds for each byte; with nothing measured the sizes stay."""
    known = [(size, times[name]) for name, size in files if name in times]
    if not known:
        return files
    rate = sum(t for _, t in known) / max(1, sum(size for size, _ in known))
    return [(name, times.get(name, size * rate)) for name, size in files]


def measured(folder, names):
    """Seconds by test file, from the JUnit files in `folder`. One cut short by a crash is passed over."""
    modules, found = {n.removesuffix(".py").replace("/", "."): n for n in names}, {}
    for report in Path(folder).glob("*.xml"):
        try:
            cases = list(ET.parse(report).getroot().iter("testcase"))
        except ET.ParseError:
            continue
        for case in cases:
            module = case.get("classname", "")
            while module and module not in modules:         # a class's name follows its module's
                module = module.rpartition(".")[0]
            if module:
                found[modules[module]] = found.get(modules[module], 0.0) + float(case.get("time", 0))
    return found


def failed_files(output):
    """The test files named in pytest's short summary (FAILED and ERROR lines), once each."""
    found = re.findall(r"^(?:FAILED|ERROR) (\S+?\.py)", output, re.M)
    return sorted({f.replace("\\", "/") for f in found})


def reasons(output, name):
    """Why `name` failed in a part, as pytest's short summary says it: one line for each test."""
    lines = [line.replace("\\", "/") for line in output.splitlines()]
    return [line[:400] for line in lines if line.startswith((f"FAILED {name}", f"ERROR {name}"))]


def command(files, extra):
    return [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--timeout", "300", "-rfE",
            *extra, *files]


@contextmanager
def turn(path, every=1.0):
    """Holds the file `path` for one whole run; waits while another run has it. Windows and Linux let go of
    it by themselves when the holder ends, however it ends."""
    with open(path, "a+b") as f:
        said = False
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not said:
                    print("waiting: another whole run of the suite is going on this PC", flush=True)
                said = True
                time.sleep(every)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def main(argv):
    with turn(Path(tempfile.gettempdir()) / "cuse-whole-suite.lock"):
        return whole(argv)


def whole(argv):
    argv = list(argv)
    if hasattr(sys.stdout, "reconfigure"):      # a failure's text may not fit the Windows encoding (issue 107)
        sys.stdout.reconfigure(errors="backslashreplace")
    parts = int(argv.pop(0)) if argv and argv[0].isdigit() else max(6, (os.cpu_count() or 6) // 2)
    parts = max(1, parts)
    save = "--save-times" in argv
    argv = [a for a in argv if a != "--save-times"]
    files = [(p.relative_to(ROOT).as_posix(), p.stat().st_size)
             for p in (ROOT / "tests").rglob("test_*.py")]
    weights = weigh(files, json.loads(TIMES.read_text(encoding="utf-8")) if TIMES.exists() else {})
    seconds = dict(weights)
    batches = sorted(deal(weights, parts * BATCHES), key=lambda names: -sum(seconds[n] for n in names))
    started = time.monotonic()
    # A temporary folder of this run's own: the usual one may belong to an administrator's session. Its
    # name is short because some tests count text with the path in it.
    temp = Path(tempfile.mkdtemp(prefix="cu-"))
    env = {**os.environ, "PYTEST_DEBUG_TEMPROOT": str(temp), "PYTHONIOENCODING": "utf-8",
           "PYTHONNOUSERSITE": "1", "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")}

    def run(names, *more):
        done = subprocess.run(command(names, [*argv, *more]), cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout

    suspects, broken, ran = [], False, False
    with ThreadPoolExecutor(parts) as pool, ThreadPoolExecutor(4) as second:
        jobs = [pool.submit(run, names, f"--junitxml={temp / f'{i}.xml'}") for i, names in enumerate(batches)]
        try:
            for number, job in enumerate(as_completed(jobs), 1):
                code, text = job.result()
                ran = ran or code != NOTHING_RAN
                last = (text.strip().splitlines() or ["no output"])[-1]
                print(f"{number}/{len(jobs)} at {time.monotonic() - started:.0f} s: {last}", flush=True)
                named = failed_files(text)
                for name in named:                      # said at once, judged at the end
                    suspects.append((name, reasons(text, name), second.submit(run, [name])))
                    print(*suspects[-1][1], sep="\n", flush=True)
                if code not in (0, NOTHING_RAN) and not named:  # crashed, or stopped before a summary: never a pass
                    broken = True
                    print(text[-3000:], flush=True)
        except BaseException:
            for p in (pool, second):                    # Ctrl+C starts no further batch
                p.shutdown(wait=False, cancel_futures=True)
            raise
    if not ran:
        broken = True
        print("no test ran")
    times = measured(temp, seconds)
    bad = 0
    for name, why, again in suspects:
        code, text = again.result()
        if code:                                        # the others have ended: now it is alone
            code, text = run([name])
        if code:
            bad += 1
            print(f"FAILS ALONE: {name}\n{text[-3000:]}")
        else:
            print(f"only in parallel: {name} (passes when run again)", *why, sep="\n    ")
    failed = bool(bad or broken)
    if not failed:                                      # kept after a failure, to look into
        shutil.rmtree(temp, ignore_errors=True)
        if save:
            TIMES.write_text(json.dumps({n: round(t, 1) for n, t in sorted(times.items())}, indent=0) + "\n",
                             encoding="utf-8")
    print(f"{'FAILED' if failed else 'passed'} in {time.monotonic() - started:.0f} s")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
