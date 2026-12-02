const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');

test('settings controls have unique IDs and valid script', () => {
  const page = fs.readFileSync(path.join(__dirname, '../electron/settings.html'), 'utf8');
  const ids = [...page.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
  assert.equal(ids.length, new Set(ids).size);
  const script = page.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(script);
  new Function(script[1]);
  for (const id of ['linkState', 'linkStatus', 'linkSite', 'allowStorage', 'allowChecks', 'sync'])
    assert.ok(ids.includes(id));
});

test('application title bar can show task status', () => {
  const page = fs.readFileSync(path.join(__dirname, '../electron/shell.html'), 'utf8');
  assert.ok(page.includes('id="appStatus"'));
  const script = page.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(script);
  new Function(script[1]);
});
