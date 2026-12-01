"""The gate on Linux and WSL (docs/designs/linux.md, section 2).

Three layers: the folder rules as pure path logic (run everywhere, posix=True); the command and
credential patterns, which are text (run everywhere); and the whole gate on real Linux paths
(run on Linux and WSL only).
"""
import os
from pathlib import Path, PurePosixPath

import pytest

from agent.hands import risk
from cuse import gate as gatemod
from cuse import platform_paths as pp
from tests.harness.test_gate import file_tool, make, policy, shell, tool  # noqa: F401  (fixtures)

LINUX = os.name != "nt"
linux_only = pytest.mark.skipif(not LINUX, reason="real Linux paths")
HOME = "/home/ann"


# ---------------------------------------------------------------- folders, as pure paths

@pytest.mark.parametrize("path", [
    "/", "/etc", "/usr", "/boot", "/var", "/opt", "/tmp", "/mnt", "/media",
    "/etc/fstab", "/etc/pacman.d", "/usr/bin/python3", "/boot/vmlinuz-linux", "/lib64/ld.so",
    "/mnt/d", "/media/ann/USB", "/run/media/ann/USB", "/home", HOME,
    f"{HOME}/Documents", f"{HOME}/Desktop", f"{HOME}/Downloads",
    "//etc", "///usr/lib", "/etc/../etc", "/tmp/../boot", "/etc/", f"{HOME}/proj/../Documents",
    "//mnt/c/Windows", "/mnt/c/./Users/ann",
])
def test_linux_roots_are_never_deleted(path):
    assert pp.protected_root(path, home=HOME, posix=True), path


@pytest.mark.parametrize("path", [
    f"{HOME}/proj/build", f"{HOME}/Documents/notes.txt", "/tmp/cuse-run/x", "/var/tmp/x",
    "/usr/local/bin/mytool", "/opt/thing/cache", "/var/log/myapp.log", "/srv/site/old",
    "/media/ann/USB/old.txt", "/mnt/d/PROJECTS/cuse/build",
])
def test_ordinary_paths_may_be_deleted(path):
    assert pp.protected_root(path, home=HOME, posix=True) == "", path


def test_translated_user_folders_are_protected():
    text = 'XDG_DESKTOP_DIR="$HOME/Schreibtisch"\nXDG_DOCUMENTS_DIR="$HOME/Dokumente"\n'
    dirs = pp.xdg_user_dirs(HOME, text)
    assert PurePosixPath(f"{HOME}/Schreibtisch") in dirs
    assert pp.protected_root(f"{HOME}/Dokumente", home=HOME, posix=True, user_dirs=dirs)
    assert not pp.protected_root(f"{HOME}/Dokumente/a.txt", home=HOME, posix=True, user_dirs=dirs)


@pytest.mark.parametrize("path,system", [
    ("/etc/hosts", True), ("/usr/share/x", True), ("/boot/loader/entries/a.conf", True),
    ("/opt/app/conf", True), ("/var/lib/x", True), ("/root/.bashrc", True),
    ("/tmp/x", False), ("/var/tmp/x", False), ("/usr/local/bin/x", False),
    (f"{HOME}/proj/x", False), ("/mnt/d/PROJECTS/x", False),
    ("/mnt/c/Windows/System32/drivers/etc/hosts", True), ("/mnt/c/Program Files/App/x.dll", True),
    ("/mnt/c/ProgramData/x", True), ("/mnt/c/Users/ann/Desktop/x.txt", False),
])
def test_writes_into_system_folders(path, system):
    assert bool(pp.in_system(path, posix=True)) is system, path


# ---------------------------------------------------------------- WSL: the Windows drives

@pytest.mark.parametrize("path,win", [
    ("/mnt/c", "C:\\"), ("/mnt/c/", "C:\\"), ("/mnt/d/PROJECTS/cuse", "D:\\PROJECTS\\cuse"),
    ("/mnt/c/Users/ann/AppData", "C:\\Users\\ann\\AppData"),
])
def test_windows_view(path, win):
    assert str(pp.windows_view(path, posix=True)) == win


@pytest.mark.parametrize("path", ["/mnt", "/mnt/wsl", "/mnt/cd/x", "/home/ann", "/tmp"])
def test_not_a_windows_drive(path):
    assert pp.windows_view(path, posix=True) is None


@pytest.mark.parametrize("path", [
    "/mnt/c", "/mnt/d", "/mnt/c/Windows", "/mnt/c/Windows/System32", "/mnt/c/Program Files",
    "/mnt/c/ProgramData", "/mnt/c/Users", "/mnt/c/Users/ann", "/mnt/c/Users/ann/Documents",
    "/mnt/c/Users/ann/OneDrive", "/mnt/c/Windows/System32/config/SAM",
])
def test_windows_roots_from_wsl(path):
    assert pp.protected_root(path, home=HOME, posix=True), path


@pytest.mark.parametrize("path", [
    "/mnt/c/Users/ann/Documents/old.docx", "/mnt/d/PROJECTS/cuse/runs/x", "/mnt/c/temp/x",
])
def test_ordinary_windows_paths_from_wsl(path):
    assert pp.protected_root(path, home=HOME, posix=True) == "", path


def test_windows_side_is_off_on_windows():
    assert pp.windows_view("/mnt/c/Windows", posix=False) is None
    assert pp.protected_root("/etc", posix=False) == ""


# ---------------------------------------------------------------- credential stores and secrets

@pytest.mark.parametrize("path", [
    f"{HOME}/.config/google-chrome/Default/Login Data", f"{HOME}/.config/chromium/Local State",
    f"{HOME}/.config/BraveSoftware/Brave-Browser/Default/Cookies",
    f"{HOME}/snap/chromium/common/chromium/Default/Login Data",
    f"{HOME}/.var/app/com.google.Chrome/config/google-chrome/Default",
    f"{HOME}/.local/share/keyrings/login.keyring", f"{HOME}/.local/share/kwalletd/kdewallet.kwl",
    f"{HOME}/.kube/config", f"{HOME}/.password-store/mail.gpg",
    f"{HOME}/.mozilla/firefox/abc.default/logins.json", f"{HOME}/.mozilla/firefox/abc.default/key4.db",
    "/mnt/c/Users/ann/AppData/Roaming/Microsoft/Credentials/ABC",
    "/mnt/c/Users/ann/AppData/Local/Google/Chrome/User Data/Default/Login Data",
])
def test_linux_credential_paths(path):
    assert gatemod.cred_path(path), path


@pytest.mark.parametrize("path", [
    f"{HOME}/.config/Code/settings.json", f"{HOME}/proj/chromium-notes.md", f"{HOME}/.config/cuse/cuse.toml",
    f"{HOME}/.local/share/applications/x.desktop",
])
def test_not_credential_paths(path):
    assert gatemod.cred_path(path) == "", path


@pytest.mark.parametrize("command", [
    "secret-tool lookup service github", "secret-tool search --all user ann",
    "python -c 'import secretstorage'", "kwallet-query -r github kdewallet",
    "cp ~/.config/google-chrome/Default/'Login Data' /tmp/x", "cat ~/.kube/config",
])
def test_linux_credential_commands(command):
    assert gatemod.cred_store(command), command


@pytest.mark.parametrize("path", [
    f"{HOME}/.kube/config", f"{HOME}/.password-store/x.gpg", str(Path.home() / ".docker" / "config.json"),
    "/etc/shadow", "/etc/sudoers.d/ann", "/etc/ssh/ssh_host_ed25519_key", "//etc/shadow",
])
def test_linux_secret_files_are_never_written(path):
    assert gatemod.secret_path(Path(path)), path


@pytest.mark.parametrize("path", [
    "/home/ann/proj/docker/rootfs/etc/sudoers", "/home/ann/proj/files/etc/ssh/ssh_host_ed25519_key.pub",
    "/home/ann/proj/.docker/config.json", r"D:\proj\docker\rootfs\etc\sudoers", r"D:\proj\.docker\config.json",
])
def test_copies_of_system_secrets_in_a_project_are_ordinary(path):
    assert gatemod.secret_path(Path(path)) == "", path


# ---------------------------------------------------------------- commands (text: run everywhere)

HARD_LINUX = [
    "rm -rf --no-preserve-root /", "rm -r --no-preserve-root /etc",
    "cat image.iso > /dev/sdb", "echo x | tee /dev/nvme0n1", "echo b > /proc/sysrq-trigger",
    "chmod -R 777 /", "chown -R ann /etc", "chmod -R a+w /usr/", "chgrp -R users '/var'",
    "chmod -R 777 //etc", "chmod -R 777 /etc/.", "chmod -R 777 /etc/*", "chmod --recursive 777 /etc",
    "chmod -R 700 ~", "crontab -r", "crontab -u ann -r", "crontab -ri",
    "sudo pacman -Syu", "sudo apt install curl", "pkexec visudo",
    "pkill -f python", "killall firefox",
    "secret-tool lookup service github",
]


@pytest.mark.parametrize("command", HARD_LINUX)
def test_hard_deny_linux_commands(make, command):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run", "delete", "system", "install"]})
    ctx.state["gate_session"] = {("shell_run", k) for k in gatemod.DEFAULT}
    d = gate.check(shell(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (command, d)


@pytest.mark.parametrize("command", [
    "chmod -R 755 ./build", "chmod -R u+w /home/ann/proj", "chmod -R u+w ~/proj", "chmod +x run.sh",
    "chmod -r notes.txt", "crontab -l", "crontab -e",
    "cat /dev/null > log.txt", "ls /proc/cpuinfo", "dd if=/dev/zero of=disk.img bs=1M count=10",
])
def test_linux_neighbours_are_not_hard_denied(make, command):
    gate, ctx = make()
    d = gate.check(shell(), {"command": command}, ctx)
    assert d.kind != "hard_deny", (command, d)


@pytest.mark.parametrize("command", [
    "pacman -S ripgrep", "pacman -U ./pkg.tar.zst", "pacman -Rns firefox", "yay -S visual-studio-code-bin",
    "paru", "makepkg -si", "apt remove nano", "apt-get purge nano", "dpkg -i ./x.deb",
    "dnf install htop", "zypper in htop", "snap install code --classic", "flatpak install flathub org.gimp.GIMP",
    "apk add curl",
])
def test_linux_system_packages_are_installs(command):
    kind, why = gatemod._install_of(command, gatemod.segments(command, "."))
    assert kind == "install", (command, kind)
    if command.startswith(("yay", "paru", "makepkg")):
        assert "AUR" in why


@pytest.mark.parametrize("command", ["echo yay done", "pacman -Q", "pacman -Ss ripgrep", "grep paru notes.txt"])
def test_not_installs(command):
    assert gatemod._install_of(command, gatemod.segments(command, "."))[0] == "", command


@pytest.mark.parametrize("command", [
    "systemctl poweroff", "systemctl --user enable cuse.timer", "systemctl restart sshd", "reboot",
    "shutdown -h now", "grub-mkconfig -o /boot/grub/grub.cfg", "mkinitcpio -P", "update-initramfs -u",
    "modprobe vfio", "sysctl -w vm.swappiness=10", "useradd bob", "passwd", "timedatectl set-timezone UTC",
    "ufw allow 22", "mount /dev/sdb1 /mnt/usb", "efibootmgr -o 0001",
])
def test_linux_system_changes(command):
    assert risk.LINUX_SYSTEM.search(command), command


@pytest.mark.parametrize("command", [
    "cat /etc/passwd", "systemctl status sshd", "ls ~/reboot-notes", "echo halted", "mountpoint -q /mnt",
    "docker run --mount type=bind,src=.,dst=/app img", "grep -rn shutdown src/", "rg passwd src",
    "git log --grep=reboot", "echo reboot", "Get-Command mount", "fdisk -l", "iptables -L", "iptables -S",
    "mount", "mount -l", 'python -c "app.mount(x)"',
])
def test_linux_reads_are_not_system_changes(command):
    assert not risk.LINUX_SYSTEM.search(command), command


def test_linux_system_rule_is_off_on_windows():
    assert risk.changes_system("reboot") is (os.name != "nt")


@linux_only
@pytest.mark.parametrize("command", ["rm -rf /*", "cd / && rm -rf *", "find / -delete", "find ~ -delete",
                                     "find /mnt/c/Users -delete", "find /etc -name '*.conf' -exec rm {} +",
                                     "rm -rf ~/*"])
def test_wiping_from_a_root_is_hard_denied(make, command):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run", "delete"]})
    ctx.state["gate_session"] = {("shell_run", k) for k in gatemod.DEFAULT}
    d = gate.check(bash(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (command, d)


def test_find_delete_targets_its_start_folders():
    seg = gatemod.segments("find build tmp -name '*.o' -delete", ".")[0]
    assert [p.name for p in seg.deletes] == ["build", "tmp"]
    assert gatemod.segments("find . -name '*.o' -print", ".")[0].deletes == []


# ---------------------------------------------------------------- the whole gate, on Linux

def bash():
    return tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": "bash",
                                                   "cwd": str(c.workdir)})


@linux_only
@pytest.mark.parametrize("command", [
    "rm -rf /etc", "rm -rf /usr/lib/python3", "rm -rf ~", "rm -r ~/Documents", "rm -rf /mnt/c/Windows",
    "rm -rf /mnt/c/Users", "rm -rf /boot/grub",
])
def test_linux_deletes_of_roots_are_hard_denied(make, command):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run", "delete", "system"]})
    ctx.state["gate_session"] = {("shell_run", k) for k in gatemod.DEFAULT}
    d = gate.check(bash(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (command, d)


@linux_only
def test_linux_write_into_etc_is_a_system_change(make):
    gate, ctx = make()
    d = gate.check(file_tool(), {"path": "/etc/cuse-test.conf"}, ctx)
    assert d.verdict == "ask" and "system" in (d.kind or "") + " ".join(getattr(d, "kinds", []) or []), d


@linux_only
def test_linux_delete_in_workdir_is_ordinary(make):
    gate, ctx = make()
    (Path(ctx.workdir) / "build").mkdir()
    d = gate.check(bash(), {"command": "rm -rf build"}, ctx)
    assert d.kind != "hard_deny", d
