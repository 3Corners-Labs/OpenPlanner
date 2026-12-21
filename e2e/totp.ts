/**
 * One-time codes of an authenticator app (RFC 6238), for the specs that sign in at a realm that
 * asks for a second factor: the first login to the bundled identity provider
 * (bundled-idp/bundled-idp.spec.ts) and the staff of the release scenarios (release/staff.ts).
 * Nothing here prints or keeps a secret or a code.
 */
import { createHmac } from 'node:crypto';

/** The realm's period (deploy/keycloak/realm.template.json, `otpPolicyPeriod`). */
export const PERIOD_SECONDS = 30;

/** Decode the base32 secret Keycloak shows when the authenticator cannot scan its code (RFC 4648). */
export function base32Decode(text: string): Buffer {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  const bytes: number[] = [];
  let bits = 0;
  let value = 0;
  for (const character of text.replace(/[\s=]/g, '').toUpperCase()) {
    value = (value << 5) | alphabet.indexOf(character);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((value >> bits) & 0xff);
    }
  }
  return Buffer.from(bytes);
}

/**
 * The one-time code of `secret` (RFC 6238: SHA-1, 6 digits, 30 seconds, the realm's policy) for
 * the period `offset` periods from `at` (milliseconds since the epoch; default now). A code
 * Keycloak has accepted is spent (RFC 6238 §5.2), so a second login within one period asks for
 * the next one, which the realm's look-ahead window accepts.
 */
export function oneTimeCode(secret: Buffer, offset = 0, at = Date.now()): string {
  const counter = Math.floor(at / 1000 / PERIOD_SECONDS) + offset;
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(BigInt(counter));
  const digest = createHmac('sha1', secret).update(message).digest();
  const start = digest[digest.length - 1] & 0x0f;
  const number = digest.readUInt32BE(start) & 0x7fffffff;
  return String(number % 1_000_000).padStart(6, '0');
}
