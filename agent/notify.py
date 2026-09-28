"""Telling the person something needs them: a sound and a Windows notification.

A run works in an app the person is not watching, and what it needs from them
(Chrome's "Allow remote debugging?", a question at the terminal) goes unseen
there. The notification is Windows' own (a toast in the corner and in the
Action Center), sent through PowerShell with no module to install.

    config.NOTIFY_SOUND = False     no sound
"""
import subprocess

from . import config

TOAST = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>{title}</text><text>{text}</text></binding></visual></toast>')
$app = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def sound():
    if not config.NOTIFY_SOUND:
        return
    try:
        import winsound
        # Beep, not MessageBeep: a machine whose sound scheme is "No sounds"
        # played nothing at all for a live run's question.
        winsound.Beep(880, 150)
        winsound.Beep(1175, 200)
    except Exception:
        print("\a", end="", flush=True)     # not Windows: the bell will have to do


def alert(title, text):
    """A sound, and a notification saying `title` and `text`. Never waits for it.
    With the cuse panel open, the panel says it instead (docs/designs/panel.md)."""
    from . import panel
    if panel.connected():
        panel.event("attention", title=title, text=text)
        return
    sound()
    clean = lambda s: s.replace("&", "and").replace("<", "").replace(">", "").replace("'", "’")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                          TOAST.format(title=clean(title), text=clean(text))],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        pass
