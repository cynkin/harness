// The Android app's native pieces, through the Capacitor bridge (window.Capacitor.Plugins), so the
// web part needs no bundler. In a plain browser none of this exists and nothing is set.
import { createLock } from './lock.js';

const P = globalThis.Capacitor && globalThis.Capacitor.Plugins;

if (P && P.CapacitorBarcodeScanner) {
  // The QR on the laptop's Settings › Devices › Pair the phone app. Returns the link, or null.
  window.cuseScan = async () => {
    const r = await P.CapacitorBarcodeScanner.scanBarcode({ hint: 0, scanInstructions: 'Point at the QR on the laptop' });
    return (r && r.ScanResult) || null;
  };
}

if (P && P.App) {
  // cuse://pair#... opened from another app (a copied link tapped in a chat, say). It only fills the
  // pairing box (pairing.js); the owner taps Pair.
  const take = (url) => { if (url && String(url).startsWith('cuse://pair#')) window.cusePairLink(url); };
  P.App.addListener('appUrlOpen', (e) => take(e && e.url));
  P.App.getLaunchUrl().then((r) => take(r && r.url)).catch(() => {});
}

// The app lock (@aparajita/capacitor-biometric-auth registers as BiometricAuthNative). Not in a plain
// browser, where there is no plugin. Nothing of the app is shown until the screen lock is passed.
if (P && P.BiometricAuthNative) {
  const cover = (() => {
    const el = document.createElement('div');
    el.className = 'phone-lock'; el.hidden = true; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', 'cuse is locked');
    const msg = document.createElement('p'); msg.textContent = 'cuse is locked';
    const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'btn primary'; btn.textContent = 'Unlock'; btn.hidden = true;
    el.append(msg, btn);
    (document.body || document.documentElement).append(el);
    return {
      show() { el.hidden = false; btn.hidden = true; },
      hide() { el.hidden = true; },
      retry() { btn.hidden = false; return new Promise((res) => btn.addEventListener('click', () => { btn.hidden = true; res(); }, { once: true })); },
    };
  })();
  const lock = createLock({ auth: P.BiometricAuthNative, cover });
  if (P.App) P.App.addListener('appStateChange', (s) => { lock.onState(!!(s && s.isActive)); });
  await lock.unlock();
}
