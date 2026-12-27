"""Runtime differences between Python 3.10 and later versions."""
import datetime as dt
import sys

if sys.version_info < (3, 11):
    import tomli as tomllib
    from exceptiongroup import BaseExceptionGroup
else:
    import tomllib
    from builtins import BaseExceptionGroup


def local_time(value: str | dt.datetime) -> dt.datetime:
    """Schedules use local wall time. Python 3.10 needs an explicit UTC offset for Z."""
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        value = dt.datetime.fromisoformat(value)
    if value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value
