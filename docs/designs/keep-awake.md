# Keep the PC awake while a run works; do not count sleep

Found on 24 Nov. The PC went into standby one second after a bench run sent a model request, at
01:34:37 (Kernel-Power 506). It woke at 10:13:15 (507). The run then counted 31,133 s against its
seconds budget and stopped. Two separate faults:

1. **Nothing keeps the PC awake while cuse works.** A run on its own, such as an overnight task, a
   scheduled run or the bench, sleeps with the idle timer.
2. **The seconds budget counts time asleep.** `time.monotonic()` on Windows keeps running through
   standby.

## Behaviour

- **`cuse/awake.py`, `hold()`:** a context manager, counted across threads and runs, so nested and
  parallel runs share one request.
  - The first holder makes one Windows power request (`PowerCreateRequest` + `PowerSetRequest` with
    `PowerRequestSystemRequired`). The last holder clears it and closes it.
  - It prevents idle sleep only. It never changes a power setting or plan, and it does not keep the
    display on. A closed lid, a chosen Sleep, or the person locking the PC still apply.
  - The request's reason, shown by `powercfg /requests`, is "cuse is running a task".
  - Elsewhere, or when the call fails, it does nothing: a run never fails for want of it.
- **`Run.go` holds it** from the start of a run to its end, for every run (children share the
  parent's hold through the count).
  - `[limits] keep_awake = 0` turns it off.
  - It is held only while the run works. A run paused by the person (`hold()`) is still holding,
    because a pause is short and the run resumes on its own.
- **`awake.clock()`:** seconds that do not advance while the PC sleeps. On Windows it is
  `QueryUnbiasedInterruptTime` (100 ns units, excludes sleep and hibernation); elsewhere,
  `time.monotonic()`.
  - The loop's run clock (`Run.started` and everything measured against it: the seconds budget,
    `left()`, `run_seconds()`, the end event's `seconds`) uses it.
  - The end event also gets `slept`, the wall seconds minus the awake seconds, when that is over 5 s,
    so a log shows a night lost to standby plainly.

## Done when

- **Tests (`tests/harness/test_awake.py`):**
  - holds are counted: two holds make one request, and it is cleared after the last;
  - a failing Windows call does not raise;
  - `clock()` is monotonic;
  - the end event's `seconds` comes from `awake.clock()`, and `slept` is written when the two clocks
    differ (monkeypatched).
- **Live:** during a run, `powercfg /requests` lists cuse under SYSTEM. After it ends, it doesn't.
  That listing needs an elevated prompt, which the harness never opens, so it is checked by the
  owner. Checked here instead: the request handle is made and cleared, and the two clocks differ by
  the time asleep.
