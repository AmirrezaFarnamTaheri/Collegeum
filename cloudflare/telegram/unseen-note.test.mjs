import test from 'node:test';
import assert from 'node:assert/strict';
import {unseenNote} from './subscribers.mjs';

const now = Date.parse('2027-01-01T00:00:00Z');

test('only an old undated advert is flagged', () => {
  const old = '2026-11-01T10:00:00Z';
  assert.match(unseenNote({last_seen_at: old}, now, false), /Not seen since 2026-11-01/);
  assert.match(unseenNote({last_seen_at: old}, now, true), /2026-11-01/);
  assert.equal(unseenNote({last_seen_at: old, deadline: '2027-02-01'}, now, false), '');
  assert.equal(unseenNote({last_seen_at: '2026-12-20T00:00:00Z'}, now, false), '');
  assert.equal(unseenNote({}, now, false), '');
});
