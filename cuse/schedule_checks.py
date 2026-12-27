"""Read back the command and calendar Windows registered for a schedule."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

from .compat import local_time


def windows_task_matches(s: dict, command: str, xml: bytes | str) -> bool:
    """Compare Task Scheduler XML, independent of localized column names and date formats."""
    try:
        # Some schtasks builds declare UTF-16 even when redirected output is in the
        # Windows code page. Preserve the actual UTF-16 stream when present.
        if isinstance(xml, bytes) and b"\0" not in xml:
            xml = xml.decode("mbcs" if os.name == "nt" else "utf-8")
        task = ET.fromstring(xml)
        for node in task.iter():
            node.tag = node.tag.split("}")[-1]
        if task.findtext("Settings/Enabled") == "false" or len(task.findall("Actions/*")) != 1:
            return False
        exe = task.findtext("Actions/Exec/Command", "").strip('"')
        args = task.findtext("Actions/Exec/Arguments", "").strip()
        if f'"{exe}" {args}' != command:
            return False
        trigger, = task.findall("Triggers/*")
        if trigger.findtext("Enabled") == "false":
            return False
        start = local_time(trigger.findtext("StartBoundary", ""))
        every = s["every"]
        picked = s.get("run_at") if every == "once" else s.get("starts")
        first = local_time(picked) if picked else None
        if first and start.date() != first.date():
            return False
        if every in ("hour", "once"):
            expected = first.strftime("%H:%M") if first else "00:00"
        else:
            expected = s["at"]
        if start.strftime("%H:%M") != expected:
            return False
        if every == "hour":
            return trigger.findtext("Repetition/Interval") in ("PT1H", "PT60M")
        if trigger.find("Repetition") is not None:
            return False
        if every == "once":
            return trigger.tag == "TimeTrigger"
        if every == "day":
            return trigger.findtext("ScheduleByDay/DaysInterval") == "1"
        days = {day.tag[:3].lower() for day in trigger.findall("ScheduleByWeek/DaysOfWeek/*")}
        expected = {"mon", "tue", "wed", "thu", "fri"} if every == "weekday" else {s.get("day") or "mon"}
        return days == expected and trigger.findtext("ScheduleByWeek/WeeksInterval", "1") == "1"
    except (ET.ParseError, ValueError, TypeError, LookupError):
        return False
