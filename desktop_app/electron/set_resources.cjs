const rcedit = require('rcedit');

const [exe, icon, version] = process.argv.slice(2);
if (!exe || !icon || !/^\d+\.\d+\.\d+$/.test(version || '')) {
  console.error('Usage: node set_resources.cjs <exe> <icon.ico> <version>');
  process.exit(2);
}
rcedit(exe, {
  icon,
  'file-version': version,
  'product-version': version,
  'version-string': {
    CompanyName: 'Помощник библиотекаря',
    FileDescription: 'Помощник библиотекаря',
    ProductName: 'Помощник библиотекаря',
    OriginalFilename: 'Помощник библиотекаря.exe',
    InternalName: 'Помощник библиотекаря',
    LegalCopyright: '© Помощник библиотекаря'
  }
}).catch(error => { console.error(error); process.exitCode = 1; });
