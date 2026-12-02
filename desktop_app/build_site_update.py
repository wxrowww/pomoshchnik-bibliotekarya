"""Create a site update bundle with public files only."""
import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
web_source = (ROOT / 'web (1).py').read_text(encoding='utf-8')
VERSION = re.search(r"^WEB_VERSION = '([^']+)'", web_source, re.M).group(1)
DESKTOP_VERSION = json.loads((ROOT / 'desktop_app/electron/package.json').read_text(encoding='utf-8'))['version']
web_desktop_version = re.search(r"^DESKTOP_RELEASE_VERSION = '([^']+)'", web_source, re.M).group(1)
if DESKTOP_VERSION != web_desktop_version:
    raise ValueError(f'Version mismatch: app {DESKTOP_VERSION}, web {web_desktop_version}')
OUTPUT = ROOT / 'desktop_app' / 'build' / f'site-update-{VERSION}.zip'
release_dir = ROOT / 'data/releases/desktop'
releases = [release_dir / name for name in (
    f'Pomoshchnik-bibliotekarya-Setup-{DESKTOP_VERSION}.exe',
    f'Pomoshchnik-bibliotekarya-{DESKTOP_VERSION}.dmg',
    f'Pomoshchnik-bibliotekarya-{DESKTOP_VERSION}.AppImage',
)]
available_releases = [path for path in releases if path.is_file()]
if not available_releases:
    raise FileNotFoundError('Нет собранных приложений в data/releases/desktop')
FILES = [ROOT / 'web (1).py', ROOT / 'payments_core.py', ROOT / 'botserver.py', ROOT / 'google_bot.py',
         *sorted((ROOT / 'data/logo/themes').glob('*.png')),
         *sorted((ROOT / 'legal').glob('*.md')), *available_releases,
         ROOT / 'deploy/nginx/sverka-fsem.ru.proxy.conf',
         ROOT / 'deploy/site.env.example', ROOT / 'deploy/README.md']


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
manifest = {'web_version': VERSION, 'desktop_version': DESKTOP_VERSION, 'files': {}}
with zipfile.ZipFile(OUTPUT, 'w') as archive:
    for source in FILES:
        if not source.is_file():
            raise FileNotFoundError(source)
        relative = source.relative_to(ROOT).as_posix()
        digest = sha256(source)
        manifest['files'][relative] = digest
        compression = zipfile.ZIP_STORED if source.suffix == '.zip' else zipfile.ZIP_DEFLATED
        archive.write(source, relative, compress_type=compression)
    archive.write(ROOT / 'desktop_app/SITE_DEPLOY.md', 'DEPLOY.md', compress_type=zipfile.ZIP_DEFLATED)
    archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8'))
print(OUTPUT)
print('SHA256', sha256(OUTPUT))
