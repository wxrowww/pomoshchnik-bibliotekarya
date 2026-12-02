const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {test} = require('node:test');

const source = fs.readFileSync(path.join(__dirname, '../electron/main.cjs'), 'utf8');
const start = source.indexOf('function accountLinkFile()');
const end = source.indexOf('function taskCompletionFile()', start);
assert.ok(start >= 0 && end > start);

test('explicit link accepts different account names and stops after a login change', async () => {
  let saved;
  const accounts = {local: 'bibliotekar_local', online: 'bibliotekar_site'};
  const context = {
    path, app: {getPath: () => '/userdata'},
    fs: {readFileSync: () => { if (!saved) throw Error('missing'); return saved; },
      mkdirSync: () => {}, writeFileSync: (_file, data) => { saved = data; },
      unlinkSync: () => { saved = undefined; }},
    session: {defaultSession: {cookies: {get: async () => [{name: 'session', value: 'ok'}]}}},
    fetch: async url => ({ok: true, json: async () => ({user: url.startsWith('http://local')
      ? accounts.local : accounts.online})}),
    AbortSignal, ONLINE: 'https://online', siteOrigin: 'http://local'
  };
  const api = vm.runInNewContext(source.slice(start, end) +
    '\n({saveAccountLink, linkedAccountsMatch, clearAccountLink})', context);
  assert.equal(await api.linkedAccountsMatch(), false);
  api.saveAccountLink('bibliotekar_local', 'bibliotekar_site');
  assert.equal(await api.linkedAccountsMatch(), true);
  accounts.online = 'another_account';
  assert.equal(await api.linkedAccountsMatch(), false);
  api.clearAccountLink();
  assert.equal(await api.linkedAccountsMatch(), false);
});
