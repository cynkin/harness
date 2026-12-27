// A task's permission chip (docs/designs/app-controls.md, "Mode"). While the task runs a choice is sent
// at once and counts from cuse's next action; otherwise it goes with the next request.

/** `o`: session() its id, going() is it running, current() the mode it has, post, done(id, mode), fail(error).
 *  `done` must make current() give the new mode at once: the chip shows it from then on. */
export function liveMode(chip, o) {
  let picked = false, sending = 0;
  chip.addEventListener('change', async () => {
    if (!o.going()) { picked = true; return; }
    picked = false; sending++;
    const id = o.session();
    try {
      // Sent before any await: the person's press goes with it (gesture.js).
      const got = await o.post(`/api/sessions/${encodeURIComponent(id)}/mode`, { mode: chip.value, was: o.current() });
      o.done(id, got.mode);
    } catch (e) { chip.value = o.current(); o.fail(e); }
    finally { sending--; }
  });
  return {
    /** The mode the next request takes, or "" for the task's own. */
    chosen: () => (picked ? chip.value : ''),
    reset() { picked = false; },
    /** Show the task's mode, unless the person's choice waits for the next request. A task that went
     *  on without that choice runs in its own mode, and the chip says so. */
    sync() { if (o.going()) picked = false; if (!picked && !sending) chip.value = o.current(); },
  };
}
