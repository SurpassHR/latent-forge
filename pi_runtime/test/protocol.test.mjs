import assert from 'node:assert/strict';
import test from 'node:test';

import { JsonlDecoder } from '../src/protocol.mjs';

test('decodes LF-delimited records across arbitrary chunks', () => {
  const records = [];
  const decoder = new JsonlDecoder((line) => records.push(JSON.parse(line)));
  decoder.push('{"a":1}\n{"b":');
  decoder.push('2}\n');
  assert.deepEqual(records, [{ a: 1 }, { b: 2 }]);
});

test('accepts CRLF but does not split on U+2028', () => {
  const records = [];
  const decoder = new JsonlDecoder((line) => records.push(JSON.parse(line)));
  decoder.push('{"text":"a\u2028b"}\r\n');
  decoder.push('{"ok":true}');
  decoder.end();
  assert.deepEqual(records, [{ text: 'a\u2028b' }, { ok: true }]);
});
