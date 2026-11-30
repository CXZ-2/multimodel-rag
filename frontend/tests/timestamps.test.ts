import { test } from 'node:test';
import assert from 'node:assert/strict';
import { formatTimestamp } from '../src/services/timestamps.ts';

test('UTC timestamp is displayed in Shanghai, including the next calendar day', () => {
  assert.match(formatTimestamp('2026-10-19T08:26:35Z'), /16:26:35/);
  assert.match(formatTimestamp('2026-10-19T20:26:35+00:00'), /20.*04:26:35/);
  assert.equal(formatTimestamp(''), '—');
});
