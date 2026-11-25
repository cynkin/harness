// Sealing for the phone: libsodium's crypto_box (X25519, then HSalsa20, then XSalsa20-Poly1305),
// byte for byte as cuse/app/seal.py. X25519 and PBKDF2 come from WebCrypto (a secure context:
// open the app over https, as `tailscale serve` gives it); the cipher is the vendored
// @noble/ciphers 1.3.0. The private key is made non-extractable: it can be used, never read.
import { hsalsa, xsalsa20poly1305 } from './vendor/noble-ciphers/salsa.js';

const subtle = globalThis.crypto && globalThis.crypto.subtle;
const SIGMA = new Uint32Array([0x61707865, 0x3320646e, 0x79622d32, 0x6b206574]);   // "expand 32-byte k"

export const ready = () => !!subtle;

export const utf8 = (s) => new TextEncoder().encode(s);
export const text = (b) => new TextDecoder().decode(b);

export function b64(bytes) {
  let s = '';
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function unb64(value) {
  const t = String(value || '').replace(/-/g, '+').replace(/_/g, '/');
  const s = atob(t + '='.repeat((4 - (t.length % 4)) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}

const words = (b) => new Uint32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length));

export async function newKeys() {
  const pair = await subtle.generateKey({ name: 'X25519' }, false, ['deriveBits']);
  const pub = new Uint8Array(await subtle.exportKey('raw', pair.publicKey));
  return { priv: pair.privateKey, pub };
}

// crypto_box_beforenm: the key both sides share.
export async function boxKey(priv, peer) {
  const pub = await subtle.importKey('raw', peer, { name: 'X25519' }, true, []);
  const shared = new Uint8Array(await subtle.deriveBits({ name: 'X25519', public: pub }, priv, 256));
  if (shared.every((b) => b === 0)) throw new Error('bad key');
  const out = new Uint32Array(8);
  hsalsa(SIGMA, words(shared), new Uint32Array(4), out);
  shared.fill(0);
  return new Uint8Array(out.buffer);
}

// nonce (24) || tag (16) || ciphertext
export function seal(key, plain) {
  const nonce = globalThis.crypto.getRandomValues(new Uint8Array(24));
  const body = xsalsa20poly1305(key, nonce).encrypt(typeof plain === 'string' ? utf8(plain) : plain);
  const out = new Uint8Array(24 + body.length);
  out.set(nonce, 0);
  out.set(body, 24);
  return out;
}

export function open(key, box) {
  if (box.length < 40) throw new Error('does not open');
  return xsalsa20poly1305(key, box.subarray(0, 24)).decrypt(box.subarray(24));
}

// The phone password's proof: PBKDF2-SHA256 of the NFC password with this phone's salt (from the
// PC). Only this hash leaves the phone, sealed; the PC keeps an Argon2id verifier of it.
export async function phoneHash(password, saltB64, iterations) {
  const k = await subtle.importKey('raw', utf8(String(password).normalize('NFC')), 'PBKDF2', false, ['deriveBits']);
  const bits = await subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: unb64(saltB64), iterations }, k, 256);
  return new Uint8Array(bits);
}

// This phone's key as the person compares it: the first 16 hex characters of
// SHA-256("cuse-device:" + public key), in groups of four (devices.fingerprint on the PC).
export async function fingerprint(pub) {
  const label = utf8('cuse-device:');
  const data = new Uint8Array(label.length + pub.length);
  data.set(label, 0); data.set(pub, label.length);
  const hex = Array.from(new Uint8Array(await subtle.digest('SHA-256', data)), (b) => b.toString(16).padStart(2, '0')).join('').slice(0, 16).toUpperCase();
  return hex.match(/.{4}/g).join(' ');
}
