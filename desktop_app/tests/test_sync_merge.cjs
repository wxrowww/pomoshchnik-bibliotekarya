const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {test} = require('node:test');

const source = fs.readFileSync(path.join(__dirname, '../electron/main.cjs'), 'utf8');
const start = source.indexOf('function mergeSnapshots(');
const end = source.indexOf('\nlet syncing = false;', start);
assert.ok(start >= 0 && end > start);
const mergeSnapshots = vm.runInNewContext(source.slice(start, end) + '\nmergeSnapshots');

test('a newer local check updates the online book status', () => {
  const old = {id: 'b1', title: 'Книга', status_fsem: 'Не проверено', checked_at: '2026-01-01'};
  const local = {user: 'alice', books: [{...old, status_fsem: 'Опасно', checked_at: '2026-11-30'}],
    readers: [], loans: []};
  const online = {user: 'alice', books: [old], readers: [], loans: []};
  assert.equal(mergeSnapshots(local, online).books[0].status_fsem, 'Опасно');
});

test('different catalog edits stop synchronization; linked accounts may have different names', () => {
  const local = {user: 'alice', books: [{id: 'b1', title: 'Книга'}], readers: [], loans: []};
  const online = {user: 'alice', books: [{id: 'b1', title: 'Другая книга'}], readers: [], loans: []};
  assert.throws(() => mergeSnapshots(local, online), /конфликт/);
  online.user = 'bob';
  online.books[0].title = 'Книга';
  assert.equal(mergeSnapshots(local, online).books[0].title, 'Книга');
});
