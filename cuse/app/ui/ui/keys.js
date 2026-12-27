// The two take-over keys the person can choose (Settings, Workspace, Desktop; docs/designs/island.md, "The keys"),
// written as in cuse.toml: "ctrl+alt+p".
import { state } from '../store.js';

export const KEYS = { handover_key: 'alt+x', browser_takeover: 'ctrl+alt+pause' };
const chosen = (name) => state.info?.config?.desktop?.[name] || KEYS[name];

/** "alt+x" -> "Alt X", "ctrl+alt+pause" -> "Ctrl Alt Pause". */
export const keyLabel = (k) => String(k || '').split('+').map((p) => p.trim()).filter(Boolean)
  .map((p) => p.charAt(0).toUpperCase() + p.slice(1).toLowerCase()).join(' ');
export const pcKey = () => keyLabel(chosen('handover_key'));
export const browserKeyName = () => keyLabel(chosen('browser_takeover'));

const MODS = [['ctrl', 'ctrlKey'], ['alt', 'altKey'], ['shift', 'shiftKey'], ['win', 'metaKey']];

// keyCode, not key: it is the key Windows registers, whatever letter Alt or AltGr makes of it.
function base(ev) {
  const c = ev.keyCode;
  if (ev.code === 'Pause' || ev.key === 'Pause' || ev.key === 'Cancel') return 'pause';     // Ctrl+Pause is "Cancel"
  if ((c >= 65 && c <= 90) || (c >= 48 && c <= 57)) return String.fromCharCode(c).toLowerCase();
  if (c >= 112 && c <= 123) return `f${c - 111}`;
  return { 145: 'scrolllock', 27: 'esc' }[c] || '';
}

/** What a keydown presses, as cuse.toml writes it; '' when it cannot be a take-over key. */
export function chordOf(ev) {
  const mods = MODS.filter(([, on]) => ev[on]).map(([m]) => m), key = base(ev);
  return key && mods.length ? [...mods, key].join('+') : '';
}

const plain = (k) => {
  const parts = String(k).toLowerCase().split('+').map((p) => p.trim());
  return [...MODS.map(([m]) => m).filter((m) => parts.slice(0, -1).includes(m)), parts.at(-1)].join('+');
};

/** Is this keydown the key that takes the run's browser over and hands it back? */
export const isBrowserKey = (ev) => chordOf(ev) === plain(chosen('browser_takeover'));
