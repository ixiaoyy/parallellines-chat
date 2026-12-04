import test from 'node:test';
import assert from 'node:assert/strict';
import { profileEmailForClient, requireMainProfile } from '../main-profile.mjs';

test('phone account alias is stable, non-deliverable, and scoped to Open WebUI', () => {
  const phone = { phone_verified: true, email_verified: false };
  const chat = 'parallellines-openwebui';
  const alias = profileEmailForClient(chat, '703', phone);
  assert.match(alias, /^[a-f0-9]{40}@phone-account\.invalid$/);
  assert.equal(profileEmailForClient(chat, '703', phone), alias);
  assert.notEqual(profileEmailForClient(chat, '704', phone), alias);
  assert.equal(profileEmailForClient('parallellines-newapi', '703', phone), undefined);
  assert.equal(profileEmailForClient('parallellines-tavern', '703', phone), undefined);
  assert.equal(profileEmailForClient(chat, '703', { email: 'a@example.invalid' }), 'a@example.invalid');
});
import { validateIdentity } from '../main-bridge.mjs';

const identity = { active: true, sub: '53', binding_id: 'a'.repeat(40), auth_expires_at: 2000000000,
  username: 'main-user', name: 'Main display', email: 'Example@example.invalid', email_verified: true };

test('trusted profile preserves stable identity and normalizes only email case', () => {
  const value = validateIdentity(identity, { now: 1000000 });
  assert.equal(value.sub, '53');
  assert.deepEqual(requireMainProfile(value), { username: 'main-user', name: 'Main display',
    email: 'example@example.invalid', email_verified: true });
});

test('unverified or incomplete profiles fail closed; no email leaks from unverified data', () => {
  for (const patch of [{ email_verified: false }, { email_verified: 'true' }, { email_verified: undefined },
    { email: '' }, { email: 'invalid' }, { username: '' }, { username: 'a'.repeat(33) }, { name: '' }]) {
    const value = validateIdentity({ ...identity, ...patch }, { now: 1000000 });
    assert.throws(() => requireMainProfile(value), /main_profile_unverified/);
    if (patch.email_verified !== undefined || Object.hasOwn(patch, 'email_verified')) assert.equal(value.email, undefined);
  }
});

test('Main roles retain exact authority values; missing legacy role grants nothing', () => {
  assert.equal(Object.hasOwn(validateIdentity(identity, { now: 1000000 }), 'role'), false);
  for (const role of ['user', 'moderator', 'admin']) {
    assert.equal(validateIdentity({ ...identity, role }, { now: 1000000 }).role, role);
  }
  for (const role of [undefined, null, '', 'root', 'ADMIN', true, 100, ['admin']]) {
    assert.throws(() => validateIdentity({ ...identity, role }, { now: 1000000 }), /main_role_invalid/);
  }
});

test('only the verified phone flag permits a profile without email', () => {
  const phone = { ...identity, email: null, email_verified: false, phone_verified: true };
  const normalize = value => validateIdentity(value, { now: 1000000 });
  assert.deepEqual(requireMainProfile(normalize(phone)), {
    username: 'main-user', name: 'Main display', email_verified: false, phone_verified: true,
  });
  for (const flag of [false, 'true', null, 1]) {
    assert.throws(() => requireMainProfile(normalize({ ...phone, phone_verified: flag })),
      /main_profile_unverified/);
  }
});
