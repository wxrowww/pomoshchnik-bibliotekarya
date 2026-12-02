"""Package the public server and native-build sources without private data."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT.parent
LINUX_PREVIEW = DESKTOP / 'pomoshchnik-bibliotekarya-linux'
VERSION = json.loads((ROOT / 'desktop_app/electron/package.json').read_text(encoding='utf-8'))['version']
SITE_UPDATE = ROOT / 'desktop_app/build/site-update-24.8.zip'
WINDOWS_INSTALLER = ROOT / f'data/releases/desktop/Pomoshchnik-bibliotekarya-Setup-{VERSION}.exe'
OUT = ROOT / 'desktop_app/build'
SERVER_ZIP = OUT / 'pomoshchnik-bibliotekarya-linux-server-24.8.zip'
BUILD_ZIP = OUT / f'desktop-app-build-kit-{VERSION}.zip'
FULL_ZIP = DESKTOP / f'pomoshchnik-bibliotekarya-release-24.8-{VERSION}.zip'

SERVER_FILES = [
    'web (1).py', 'payments_core.py', 'botserver.py', 'google_bot.py',
    'worker_core.py', 'fsem_files/exportfsm.docx', 'start.sh', 'start.bat',
    'deploy/site.env.example', 'deploy/README.md',
    'deploy/nginx/sverka-fsem.ru.proxy.conf',
]
SERVER_FILES += [p.relative_to(ROOT).as_posix() for p in (ROOT / 'legal').glob('*.md')]
SERVER_FILES += [p.relative_to(ROOT).as_posix() for p in (ROOT / 'data/logo/themes').glob('*.png')]
LAUNCHERS = ['install.sh', 'run.sh', 'server.sh', 'start-all.sh', 'stop.sh',
             'requirements.txt', 'README-LINUX.txt']
APP_FILES = [
    'desktop_app/README.md', 'desktop_app/BUILD.md',
    'desktop_app/build_backend.ps1', 'desktop_app/build_backend.sh',
    'desktop_app/build_release.ps1', 'desktop_app/build_release_mac.sh',
    'desktop_app/build_installer.ps1', 'desktop_app/build_linux.sh',
    'desktop_app/build_macos.sh', 'desktop_app/requirements-build.txt',
    'desktop_app/build_icon.py',
]
APP_FILES += [p.relative_to(ROOT).as_posix() for p in (ROOT / 'desktop_app/electron').iterdir()
              if p.is_file() and p.suffix in ('.cjs', '.html', '.json', '.ico', '.png')]
APP_FILES += [p.relative_to(ROOT).as_posix() for p in (ROOT / 'desktop_app/electron/scripts').glob('*.cjs')]


def add(archive: zipfile.ZipFile, source: Path, name: str) -> None:
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.name in ('.env', 'users.json', 'library.json', 'payments.json'):
        raise ValueError(f'Private file in release: {source}')
    archive.write(source, name, compress_type=zipfile.ZIP_DEFLATED)


def make_zip(path: Path, files: list[str], launchers: bool = False) -> None:
    with zipfile.ZipFile(path, 'w') as archive:
        for name in sorted(set(files)):
            add(archive, ROOT / name, name)
        if launchers:
            for name in LAUNCHERS:
                add(archive, LINUX_PREVIEW / name, name)
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f'Broken ZIP entry: {bad}')


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    make_zip(SERVER_ZIP, SERVER_FILES, launchers=True)
    make_zip(BUILD_ZIP, SERVER_FILES + APP_FILES)
    if not SITE_UPDATE.is_file() or not WINDOWS_INSTALLER.is_file():
        raise FileNotFoundError('Build site-update and Windows installer first')
    readme = (
        'Помощник библиотекаря — выпуск 24.8 / приложение 0.5.13\n\n'
        'Windows: Pomoshchnik-bibliotekarya-Setup-0.5.13.exe — установщик с ярлыком.\n'
        'Linux: linux-server ZIP → распаковать → bash install.sh; ярлык создаётся на рабочем столе.\n'
        'Linux AppImage и macOS DMG собираются из build-kit на соответствующей ОС.\n'
        'site-update ZIP — обновление существующего сайта без пользовательских данных.\n'
        'Реальные платежи ЮKassa не включены до доступа владельца магазина.\n'
    )
    with zipfile.ZipFile(FULL_ZIP, 'w') as archive:
        archive.writestr('README.txt', readme)
        for source in (WINDOWS_INSTALLER, SERVER_ZIP, BUILD_ZIP, SITE_UPDATE):
            archive.write(source, source.name, compress_type=zipfile.ZIP_STORED)
    with zipfile.ZipFile(FULL_ZIP) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f'Broken ZIP entry: {bad}')
    for path in (SERVER_ZIP, BUILD_ZIP, FULL_ZIP):
        print(f'{path} ({path.stat().st_size:,} bytes)')


if __name__ == '__main__':
    main()
