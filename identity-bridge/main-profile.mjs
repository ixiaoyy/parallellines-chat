import { createHash } from 'node:crypto';
import { MainAuthorityError } from './main-bridge.mjs';

// Open WebUI requires a nonempty email field even when accounts are bound by
// verified OIDC subject. Never expose the alias to another client or verify it.
export function profileEmailForClient(clientId, sub, profile) {
  if (clientId === 'parallellines-openwebui' && profile.phone_verified === true && !profile.email) {
    const local = createHash('sha256').update(`pingx:openwebui:v1:${sub}`).digest('hex').slice(0, 40);
    return `${local}@phone-account.invalid`;
  }
  return profile.email;
}

// Only use profile data returned by the authenticated Main session-state endpoint.
// No email, username, or display name is ever an account lookup key here.
export function requireMainProfile(identity) {
  const { username, name, email, email_verified, phone_verified } = identity;
  if (typeof username !== 'string' || !username.trim() || Array.from(username).length > 32 ||
      typeof name !== 'string' || !name.trim() || Array.from(name).length > 80) {
    throw new MainAuthorityError('main_profile_unverified');
  }
  if (email_verified === true && typeof email === 'string' && email.length <= 255 &&
      /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return { username, name, email: email.toLowerCase(), email_verified: true };
  }
  if (phone_verified === true && email_verified !== true && email === undefined) {
    return { username, name, email_verified: false, phone_verified: true };
  }
  throw new MainAuthorityError('main_profile_unverified');
}
