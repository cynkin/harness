// What the page and the desktop shell (desktop/src-tauri/src/main.rs) tell each other about tasks and the
// server: how many tasks are going, so the shell can ask before its window is closed; and that the shell
// started a stopped server again. In a browser there is no shell, and nothing here acts.
import { isLive } from '../dom.js';

const RESTARTED = 'cuse stopped unexpectedly and was started again. A task that was running has stopped; open it to see how far it got.';

/** `sessions()` gives the runs the page knows; `onRestart(words)` tells the person. Returns the function to
 * call when the list of runs changed. */
export function linkShell(sessions, onRestart, shell = globalThis.window?.__TAURI__?.event) {
  let told = null;
  const tell = () => {
    const n = sessions().filter((s) => isLive(s.status)).length;
    if (!shell?.emit || n === told) return;
    told = n;
    shell.emit('cuse-running', n)?.catch?.(() => { told = null; });
  };
  shell?.listen?.('cuse-server-restarted', () => onRestart(RESTARTED))?.catch?.(() => {});
  return tell;
}
