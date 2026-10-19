"""Put back the files one cuse-hands change copied before it ran.

    python scripts/hands_undo.py              # the changes, newest first
    python scripts/hands_undo.py 20261019-101500
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.path.join(ROOT, "runs", "hands")


def main():
    if not os.path.isdir(FOLDER):
        sys.exit("no changes yet")
    if len(sys.argv) < 2:
        for change in sorted(os.listdir(FOLDER), reverse=True)[:20]:
            with open(os.path.join(FOLDER, change, "change.json"), encoding="utf-8") as f:
                c = json.load(f)
            what = c["input"].get("command") or c["input"].get("file_path")
            print(f"{change}  {c['level']:5}  {c['tool']}: {str(what)[:80]}  ({len(c['kept'])} kept)")
        return
    folder = os.path.join(FOLDER, sys.argv[1])
    with open(os.path.join(folder, "change.json"), encoding="utf-8") as f:
        c = json.load(f)
    for original, copy in c["kept"].items():
        shutil.copy2(os.path.join(folder, copy), original)
        print(f"put back {original}")
    for path in c["not_kept"]:
        print(f"not kept, so not put back: {path}")
    if not c["kept"]:
        print("nothing was copied before this change (a new file, or a folder)")


if __name__ == "__main__":
    main()
