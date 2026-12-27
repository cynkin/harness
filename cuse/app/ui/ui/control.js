// The two notices about the control program (internal notes, "Control closed or stopped"):
// installed but closed, once for each closing; and stopped by the person while a task needs windows, with
// the one press that lets that task go on with cuse's own code. The server decides both (cuse/app/runs.py,
// control_watch.py); the press is guarded there like an answer to a request (gesture.js, answer_guard.py).
import { post, enc } from '../api.js';
import { clip } from '../dom.js';
import { load, save } from '../store.js';
import { toast } from '../app.js';
import { byHand, byWindows } from './gesture.js';

const TOLD = 'cuse.control-closed';                 // the last closing told, also across a reload and a second window
const onPhone = () => !!globalThis.CUSE_TRANSPORT;  // there the choice is not offered, and the server refuses it
let closed = null;
const stopped = new Map();                          // task -> its toast

function tellClosed(id) {
  closed?.remove(); closed = null;
  if (!id || onPhone() || load(TOLD, '') === id) return;
  save(TOLD, id);
  closed = toast('Control is installed but not open. Until you open it, cuse does the work itself, which is slower.', 'warn', { seconds: 12 });
}

function tellStopped({ session, id, goal }) {
  stopped.get(session)?.remove(); stopped.delete(session);
  if (!id) return;
  const text = `Control is stopped, so “${clip(goal, 40)}” cannot use windows until you start it again.`;
  if (onPhone()) { stopped.set(session, toast(`${text} You can also let it go on without Control, at the PC.`, 'warn', { stays: true })); return; }
  const run = async (ev) => {
    const b = ev.currentTarget;
    byHand(b) || byWindows(ev);                     // neither: the server says why it does not count
    b.disabled = true;
    try {
      await post(`/api/requests/${enc(id)}`, { answer: 'session' });
      stopped.get(session)?.remove(); stopped.delete(session);
      toast('This task goes on without Control until you start it again.');
    } catch (e) { toast(e.message, 'error'); b.disabled = false; if (b.isConnected) b.focus(); }
  };
  stopped.set(session, toast(text, 'warn', { stays: true, action: { label: 'Continue without Control', run } }));
}

/** True when the stream's message was one of these. */
export function controlMessage(m) {
  if (m.type === 'control_closed') tellClosed(m.id);
  else if (m.type === 'control_stopped') tellStopped(m);
  else return false;
  return true;
}

/** The stream was lost for a while: a stop may have ended unheard. */
export function forgetStopped() {
  for (const t of stopped.values()) t.remove();
  stopped.clear();
}
