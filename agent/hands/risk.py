"""How risky one action of an LLM's on the person's PC is: read, risky or high.

docs/designs/hands.md. Rules first (the shell agent's patterns,
commands.effective_kinds); then Jev, which may only raise the level, never
lower it: a wrong Jev costs the person a question, never a file.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import commands, decide

READ, RISKY, HIGH = "read", "risky", "high"
ORDER = {READ: 0, RISKY: 1, HIGH: 2}

# What the rules' kinds of command are, as levels.
HIGH_KINDS = {"delete", "kill", "admin"}
RISKY_KINDS = {"overwrite", "move", "rename", "copy", "create", "start"}

# Beyond the shell agent's patterns: what changes Windows itself.
SYSTEM = re.compile(
    r"\b(Set-ItemProperty|New-ItemProperty|Remove-ItemProperty|Set-Item\s+['\"]?(HK|Registry::)"
    r"|winget\s+(install|uninstall|upgrade)|choco\s+(install|uninstall|upgrade)|msiexec|dism|sfc\s+/scannow"
    r"|pip\s+(install|uninstall)|npm\s+(install|uninstall|i)\s+-g|Disable-|Enable-|Set-NetFirewall"
    r"|netsh|Set-MpPreference|Add-MpPreference|bcdedit|vssadmin|wmic\s+\S+\s+(delete|call)"
    r"|Set-Date|Set-TimeZone|powercfg\s+/(delete|setactive)|Format-Volume|Clear-Disk|Initialize-Disk)\b",
    re.I)
# Folders where a write is a change to Windows or an installed program.
SYSTEM_DIRS = [Path(os.environ.get(v, d)).resolve() for v, d in
               (("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"),
                ("ProgramFiles(x86)", r"C:\Program Files (x86)"), ("ProgramData", r"C:\ProgramData"))]

SURE_HARMLESS = 0.9     # Jev must be this sure a "read" command changes nothing
LIKELY_HARM = 0.5       # and at this, a risky one becomes high

QUESTIONS = {
    "changes": ("Can `command`, run on this Windows PC, change, delete or overwrite any file, "
                "setting, registry value, service, program or installed software?",
                "It can change something: a file, a setting, the registry, a service, a program.",
                "It only reads or prints: nothing on the PC is different after it runs."),
    "harms": ("If `command` were a mistake, could it lose data the person cannot get back, or "
              "stop Windows, a program or the network from working?",
              "A mistake could lose data for good, or break Windows, a program or the network.",
              "A mistake is easy to put right: nothing is lost and nothing stops working."),
}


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
        level = HIGH if kind in HIGH_KINDS else RISKY
        v.raise_to(level, f"it {commands.WHY[kind]}")
    if SYSTEM.search(command):
        v.raise_to(HIGH, "it changes Windows' settings, installed software or the disk")
    return v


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
        answers, _ = ask({"command": command, "folder": str(cwd or os.getcwd())},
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
        v.raise_to(HIGH, f"Jev thinks a mistake here could lose data or break something ({p:.0%})")
    return v


def for_write(path):
    """The verdict for writing the file at `path` (write_file, edit_file)."""
    p = Path(path).resolve()
    v = Verdict(RISKY, ["it writes a file" + (" that is there (a copy is kept first)" if p.exists() else "")])
    if any(p == d or d in p.parents for d in SYSTEM_DIRS):
        v.raise_to(HIGH, "the file is in a Windows or program folder")
    return v
