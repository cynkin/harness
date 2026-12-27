"""How risky one action of an LLM's on the person's PC is: read, risky or high.

docs/designs/hands.md. Rules first (the shell agent's patterns,
commands.effective_kinds); then Jev, which may only raise the level, never
lower it: a wrong Jev costs the person a question, never a file.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from cuse import platform_paths

from .. import commands, decide

READ, RISKY, HIGH = "read", "risky", "high"
ORDER = {READ: 0, RISKY: 1, HIGH: 2}

# What the rules' kinds of command are, as levels.
HIGH_KINDS = {"delete", "kill", "admin"}
# Only what deletes or changes what is there is asked about (the owner, 19 Oct); a copy or a new file is noted, never asked.
RISKY_KINDS = {"overwrite", "move", "rename", "start"}
NEW_KINDS = {"copy", "create"}

# Beyond the shell agent's patterns: what changes Windows itself.
SYSTEM = re.compile(
    r"\b(Set-ItemProperty|New-ItemProperty|Remove-ItemProperty|Set-Item\s+['\"]?(HK|Registry::)"
    r"|winget\s+(install|uninstall|upgrade)|choco\s+(install|uninstall|upgrade)|msiexec|dism|sfc\s+/scannow"
    r"|pip\s+(install|uninstall)|npm\s+(install|uninstall|i)\s+-g|Disable-|Enable-|Set-NetFirewall"
    r"|netsh(?![^\n;|&]*\b(?:show|dump)\b)|Set-MpPreference|Add-MpPreference|bcdedit|vssadmin|wmic\s+\S+\s+(delete|call)"
    r"|Set-Date|Set-TimeZone|powercfg\s+/(delete|setactive)|Format-Volume|Clear-Disk|Initialize-Disk)\b",
    re.I)
# Linux (docs/designs/linux.md, section 2): power, services, boot, kernel, users, clock, firewall,
# disks. Only as the command itself (the start of a command in the line), never a word that is
# searched for or echoed (`grep -rn shutdown`, `docker run --mount`), and never their listings
# (`mount` alone, `fdisk -l`, `iptables -L`). Off Windows only.
LINUX_SYSTEM = re.compile(
    r"(?:^|[;&|({\n]\s*|\bsudo\s+|\bexec\s+)(?:"
    r"systemctl\s+(?:-{1,2}\S+\s+)*(?:poweroff|reboot|halt|suspend|hibernate|kexec|isolate|enable|disable"
    r"|mask|unmask|stop|start|restart|daemon-reexec|set-default)"
    r"|(?:shutdown|poweroff|reboot|halt)(?![\w.-])"
    r"|(?:update-grub|grub-mkconfig|grub-install|grub2-mkconfig|mkinitcpio|update-initramfs|dracut|bootctl"
    r"|efibootmgr|modprobe|insmod|rmmod)(?![\w.-])"
    r"|sysctl\s+(?:-\w+\s+)*-w|timedatectl\s+set-\w+|hostnamectl\s+set-\w+"
    r"|(?:useradd|userdel|usermod|groupadd|groupdel|gpasswd|chsh|visudo|passwd)(?![\w.-])"
    r"|ufw\s+(?:enable|disable|allow|deny|reset|delete)|nft\s+(?:add|delete|flush)"
    r"|iptables(?![\w.-])(?!\s+(?:-[LSnv]+|--list)\b)"
    r"|mount\s+(?!-l\b|--list\b)\S|(?:umount|swapon|swapoff|losetup|cryptsetup|lvcreate|lvremove|vgremove"
    r"|parted|sgdisk)(?![\w.-])"
    r"|fdisk(?![\w.-])(?!\s+-l\b))", re.M)


def changes_system(text: str) -> bool:
    """The line changes the system: Windows' settings everywhere, and off Windows the Linux commands."""
    return bool(SYSTEM.search(text) or (os.name != "nt" and LINUX_SYSTEM.search(text)))
# Folders where a write is a change to Windows or an installed program.
# Off Windows: the system's own folders (cuse/platform_paths.py, docs/designs/linux.md, section 2).
SYSTEM_DIRS = ([Path(os.environ.get(v, d)).resolve() for v, d in
                (("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"),
                 ("ProgramFiles(x86)", r"C:\Program Files (x86)"), ("ProgramData", r"C:\ProgramData"))]
               if os.name == "nt" else [Path(str(d)) for d in platform_paths.system_dirs(posix=True)])

SURE_HARMLESS = 0.9     # Jev must be this sure a "read" command changes nothing
LIKELY_HARM = 0.5       # and at this, a risky one becomes high

# Jev is asked what the command does as written, with the facts code can see
# (`paths`: which of the paths it names are there, and how big), never "what if
# it were a mistake": that asked about recoverability, and a pipe that empties
# its own file (gc x | sc x) scored 0.46.
QUESTIONS = {
    "changes": ("Can `command`, run on this Windows PC in `folder`, change, delete or overwrite any "
                "file, setting, registry value, service, program or installed software that exists "
                "now? Creating a new file or folder does not count.",
                "Something that exists now is different or gone after it runs.",
                "It only reads, prints or adds new files: everything that existed is as it was."),
    "harms": ("Run exactly as written in `folder`, does `command` destroy, empty or replace data "
              "that exists now (see `paths`), or stop Windows, a program or the network from "
              "working? Count every step of a pipeline, including a file written while it is read.",
              "Data that exists now is gone, emptied or replaced, or something stops working.",
              "Every file named in `paths` keeps its contents, and everything still works."),
}
PATH_WORD = re.compile(r"""(['"])(.+?)\1|([^\s|;&<>(){}'"]+)""")


@dataclass
class Verdict:
    level: str
    why: list = field(default_factory=list)
    jev: dict = field(default_factory=dict)     # {question: probability of yes}

    def raise_to(self, level, why):
        if ORDER[level] > ORDER[self.level]:
            self.level = level
        self.why.append(why)


def by_rules(command, cwd=None):
    """The rules' verdict alone."""
    found = commands.effective_kinds(command, cwd)
    v = Verdict(READ)
    for kind in found:
        level = HIGH if kind in HIGH_KINDS else READ if kind in NEW_KINDS else RISKY
        v.raise_to(level, f"it {commands.WHY[kind]}")
    if changes_system(command):
        v.raise_to(HIGH, "it changes Windows' settings, installed software or the disk" if os.name == "nt"
                   else "it changes the system's settings, services, users, installed software or a disk")
    there = paths(command, cwd)
    for m in WRITES.finditer(command):                  # commands' patterns miss the sc alias
        name = m.group(2) or m.group(4)
        if name in there or "$" in name:                # a variable: where it points is not known
            v.raise_to(RISKY, f"it writes {name}, which is there")
    if same := emptied(command, there):
        v.raise_to(HIGH, f"it writes {same} while reading it, which empties it")
    copy = COPY_ONTO.search(command)
    if copy and copy.group(2).strip("'\"") in there:
        v.raise_to(RISKY, f"it copies over {copy.group(2)}, which is there")
    return v


READS = re.compile(r"\b(?:Get-Content|gc|cat|type)\s+(?:-(?:Literal)?Path\s+)?(['\"]?)([^\s'\"|;]+)\1", re.I)
WRITES = re.compile(r"\b(?:Set-Content|Out-File|sc)\s+(?:-(?:File|Literal)?Path\s+)?(['\"]?)([^\s'\"|;]+)\1"
                    r"|>\s*(['\"]?)([^\s'\"|;>]+)\3", re.I)
COPY_ONTO = re.compile(r"\b(?:Copy-Item|copy|cp)\s+(?:-\S+\s+)*\S+\s+(?:-Destination\s+)?(['\"]?)([^\s'\"|;]+)\1", re.I)


def emptied(command, there):
    """The existing file a pipeline both reads and writes (gc x | sc x: the
    write opens it empty before the read), or None."""
    for part in re.split(r"[;\n]", command):
        read = {m.group(2).lower() for m in READS.finditer(part)}
        for m in WRITES.finditer(part):
            name = m.group(2) or m.group(4)
            if name and name.lower() in read and name in there:
                return name
    return None


def paths(command, cwd=None):
    """{word: what is there} for each word of `command` that names an existing
    file or folder: "a file of N bytes", "a folder"."""
    base, found = Path(cwd or os.getcwd()), {}
    for m in PATH_WORD.finditer(command):
        word = m.group(2) or m.group(3)
        if word.startswith("-") or len(word) > 260:
            continue
        try:
            p = base / word
            p, far = platform_paths.led(p)
            if far:                                     # never looked at before the verdict (issue 114)
                if re.match(r"[\\/]{2}[^\\/]+[\\/]+[^\\/]", str(p)):
                    found[word] = "a network path, not looked at"
            elif p.is_file():
                found[word] = f"a file of {p.stat().st_size} bytes"
            elif p.is_dir() and word not in (".", ".."):
                found[word] = "a folder"
        except (OSError, ValueError):
            pass
    return found


def judge(command, cwd=None, ask=None):
    """The verdict for `command`: the rules', then raised by Jev. `ask` stands in
    for decide.ask in tests."""
    v = by_rules(command, cwd)
    if v.level == HIGH:
        return v                            # nothing above it to raise to
    ask = ask or decide.ask
    key = "changes" if v.level == READ else "harms"
    q, yes, no = QUESTIONS[key]
    try:
        answers, _ = ask({"command": command, "folder": str(cwd or os.getcwd()),
                          "paths": paths(command, cwd) or "none of the words is an existing path"},
                         {key: decide.noul({"question": q}, yes=yes, no=no)})
        p = float(answers[key]["noul"])
    except Exception as e:                  # Jev unreachable: nothing read is taken on trust
        if v.level == READ:
            v.raise_to(RISKY, f"Jev could not be asked ({str(e)[:80]}), so it is not taken as only reading")
        return v
    v.jev[key] = round(p, 3)
    if key == "changes" and p > 1 - SURE_HARMLESS:
        v.raise_to(RISKY, f"Jev thinks it may change something ({p:.0%})")
    elif key == "harms" and p >= LIKELY_HARM:
        v.raise_to(HIGH, f"Jev thinks it could destroy data that is there or break something ({p:.0%})")
    return v


def for_write(path):
    """The verdict for writing the file at `path` (write_file, edit_file)."""
    p = platform_paths.resolved(path)
    v = Verdict(RISKY, ["it changes a file that is there (a copy is kept first)"]) if platform_paths.exists(p)         else Verdict(READ, ["it writes a new file"])
    if os.name != "nt":
        if why := platform_paths.in_system(p, posix=True):
            v.raise_to(HIGH, f"the file is in {why}")
    elif any(p == d or d in p.parents for d in SYSTEM_DIRS):
        v.raise_to(HIGH, "the file is in a Windows or program folder")
    return v
