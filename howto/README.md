# How-to notes, per app and per site

Notes you write for cuse, one file per app or site. Each line that starts with
`- ` is read at the start of a run there and shown to Jev and the advisor with
the lessons earlier runs kept (`agent/memory.py`), as hints to check against
the screen, never as orders.

The file is named after the site or app, as the run log prints it after
`memory:`, with anything but letters, digits, `.` and `-` made `-`:

| where the run works | file |
|---|---|
| booking.com | `booking.com.md` |
| Notepad | `app-notepad.exe.md` |
| a local page | its path, e.g. `-e-projects-cuse-tests-fixtures-form-index.html.md` |

Example, `app-notepad.exe.md`:

```
- Save As is on the File menu; the file name box is at the bottom.
- Settings is the gear at the top right, not on a menu.
```

A line that names a web address or an email, or talks to AI agents, is not
read: the same rule as for the lessons runs keep.
