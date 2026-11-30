// The app lock: the phone's own screen lock (biometric or device PIN) is asked for when the app
// opens and when it comes back after more than 5 minutes in the background. The logic is here, with
// the plugin and the cover passed in, so the tests drive it without a phone.
//   auth:  {checkBiometry(), authenticate(options)}   (@aparajita/capacitor-biometric-auth)
//   cover: {show(), hide(), retry() -> Promise resolved when the owner taps "Unlock"}
export const GRACE_MS = 5 * 60 * 1000;

export function createLock({ auth, cover, now = () => Date.now(), grace = GRACE_MS }) {
  let busy = null;
  let hiddenAt = null;

  async function hasScreenLock() {
    try {
      const info = await auth.checkBiometry();
      return !!(info && (info.isAvailable || info.deviceIsSecure));
    } catch { return true; }                     // cannot tell: ask, and let authenticate decide
  }

  /** Cover the app and ask until the phone's screen lock is passed. */
  function unlock() {
    if (busy) return busy;
    busy = (async () => {
      cover.show();
      try {
        if (!(await hasScreenLock())) return;    // no screen lock set on this phone: nothing to ask
        for (;;) {
          try {
            await auth.authenticate({ reason: 'Unlock cuse', androidTitle: 'Unlock cuse', androidSubtitle: 'Use your fingerprint, face or screen lock', allowDeviceCredential: true });
            return;
          } catch { await cover.retry(); }
        }
      } finally { cover.hide(); busy = null; }
    })();
    return busy;
  }

  /** The app going to the background (isActive false) or coming back (true). */
  function onState(isActive) {
    if (!isActive) { if (hiddenAt === null) hiddenAt = now(); return null; }
    const away = hiddenAt === null ? 0 : now() - hiddenAt;
    hiddenAt = null;
    return away > grace ? unlock() : null;
  }

  return { unlock, onState, get locked() { return !!busy; } };
}
