const {app, BrowserWindow, WebContentsView, ipcMain, session, shell, Notification, dialog} = require('electron');
const {spawn} = require('child_process');
const {createServer} = require('net');
const http = require('http');
const path = require('path');
const fs = require('fs');
const os = require('os');
const {randomUUID, createHash} = require('crypto');
const {Readable} = require('stream');
const {pipeline} = require('stream/promises');
const ROOT = process.platform === 'darwin' && app.isPackaged
  ? path.resolve(__dirname, '..') : path.resolve(__dirname, '../..');
function requestedSite(argv) {
  const flag = argv.find(value => value.startsWith('--site=')) ||
    argv.find(value => value.startsWith('--site-url='));
  const raw = flag ? flag.slice(flag.indexOf('=') + 1) : '';
  if (!raw) return '';
  let url;
  try { url = new URL(raw); } catch { throw new Error('Некорректный адрес после --site='); }
  const local = ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
  const official = url.hostname === 'sverka-fsem.ru';
  if ((local && url.protocol !== 'http:') || (official && url.protocol !== 'https:') ||
      (!local && !official) || url.username || url.password || url.search || url.hash || url.pathname !== '/')
    throw new Error('Разрешён только локальный HTTP-адрес или https://sverka-fsem.ru');
  return url.origin;
}
const ONLINE = requestedSite(process.argv) ||
  (!app.isPackaged && process.env.FSEM_PREVIEW_SITE_URL
    ? process.env.FSEM_PREVIEW_SITE_URL.replace(/\/$/, '') : 'https://sverka-fsem.ru');
if (!app.isPackaged && process.env.FSEM_PREVIEW_USERDATA)
  app.setPath('userData', path.resolve(process.env.FSEM_PREVIEW_USERDATA));
const BACKEND_EXE = path.join(ROOT, 'desktop_app/backend_bin',
  process.platform === 'win32' ? 'FSEMBackend.exe' : 'FSEMBackend');
const DESKTOP_VERSION = require('./package.json').version;
const RELEASE_PLATFORM = process.platform === 'darwin'
  ? (process.arch === 'arm64' ? 'macos-arm' : 'macos-intel')
  : ({win32: 'windows', linux: 'linux'}[process.platform] || 'linux');
const BAR_HEIGHT = 48;
const desktopSiteCSS = `
  /* The site and desktop app use the same page markup and layout. */
  #__cookieBanner, #aiFab, #siteAppBanner, .site-footer, .lp-footer, footer,
  .nav-sidebar .desktop-open-link, .nav-sidebar .desktop-download-link,
  .nav-sidebar a[href="/tariff"], .d-device-choice a[href="/desktop/download"] { display: none !important; }
  .nav-brand-row .sb-collapse-btn { display: none !important; }
  .nav-sidebar .nav-toggle { display: none !important; }
  .desktop-presence { margin: auto 12px 8px; padding: 10px 12px; border: 1px solid var(--line);
    border-radius: 10px; color: var(--fg-2); font-size: 12px; display: flex; align-items: center; gap: 9px; }
  .desktop-presence::before { content: ''; width: 7px; height: 7px; flex: none; border-radius: 50%; background: #68c58a; }
  body.sb-collapsed .desktop-presence, body.sb-collapsed .nav-tariff-info { display: none !important; }
`;
let window, settingsWindow, siteView, server, siteOrigin;
let siteLoaded = false;
let themeSyncPending = false;
let mode = 'local';
let currentTheme = 'green';
let currentStatus = '';
let versionInfo = {desktop: DESKTOP_VERSION, local: 'загрузка…', online: 'не проверено', updateReady: false, onlineCompatible: false};
let updatePackage = null;
let updatePromise = null;
let updatePromptedVersion = '';
let permissionRevision = 0;

function newerVersion(candidate, installed) {
  const a = String(candidate || '').split('.').map(Number);
  const b = String(installed || '').split('.').map(Number);
  for (let i = 0; i < 3; i++) {
    if ((a[i] || 0) > (b[i] || 0)) return true;
    if ((a[i] || 0) < (b[i] || 0)) return false;
  }
  return false;
}
let pendingLink = null;
let deviceId;
const activeRemoteTasks = new Set();
function accountLinkFile() {
  return path.join(app.getPath('userData'), 'account-link.json');
}
function accountLink() {
  try {
    const value = JSON.parse(fs.readFileSync(accountLinkFile(), 'utf8'));
    return typeof value.localUser === 'string' && typeof value.onlineUser === 'string' ? value : null;
  } catch { return null; }
}
function saveAccountLink(localUser, onlineUser) {
  const file = accountLinkFile();
  fs.mkdirSync(path.dirname(file), {recursive: true});
  fs.writeFileSync(file, JSON.stringify({localUser, onlineUser}), {mode: 0o600});
}
function clearAccountLink() {
  try { fs.unlinkSync(accountLinkFile()); } catch {}
}
async function authenticatedUser(origin) {
  if (!origin) return null;
  const cookies = await session.defaultSession.cookies.get({url: origin});
  if (!cookies.length) return null;
  const response = await fetch(origin + '/api/desktop/identity', {
    headers: {Cookie: cookies.map(c => `${c.name}=${c.value}`).join('; ')},
    signal: AbortSignal.timeout(7000)
  });
  if (!response.ok) return null;
  const data = await response.json();
  return typeof data.user === 'string' ? data.user : null;
}
async function linkedAccountsMatch() {
  const link = accountLink();
  if (!link || !siteOrigin) return false;
  const [localUser, onlineUser] = await Promise.all([
    authenticatedUser(siteOrigin), authenticatedUser(ONLINE)
  ]);
  return localUser === link.localUser && onlineUser === link.onlineUser;
}
function taskCompletionFile() {
  return path.join(app.getPath('userData'), 'remote-task-completions.json');
}
function taskCompletion(id) {
  try { return JSON.parse(fs.readFileSync(taskCompletionFile(), 'utf8'))[id] || null; }
  catch { return null; }
}
function rememberTaskCompletion(id, outcome) {
  let saved = {};
  try { saved = JSON.parse(fs.readFileSync(taskCompletionFile(), 'utf8')); } catch {}
  saved[id] = {...outcome, at: Date.now()};
  saved = Object.fromEntries(Object.entries(saved).filter(([, value]) =>
    value && Date.now() - Number(value.at || 0) < 7 * 86400000).slice(-100));
  const file = taskCompletionFile();
  fs.mkdirSync(path.dirname(file), {recursive: true});
  const temporary = file + '.tmp';
  fs.writeFileSync(temporary, JSON.stringify(saved), {mode: 0o600});
  fs.renameSync(temporary, file);
}
async function acknowledgeRemoteTask(task, origin, outcome) {
  const cookies = await session.defaultSession.cookies.get({url: origin});
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const response = await fetch(origin + '/api/desktop/devices', {
        method: 'POST', signal: AbortSignal.timeout(7000),
        headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1',
          Cookie: cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')},
        body: JSON.stringify({id: getDeviceId(), action: 'task_done', task_id: task.id,
          ok: outcome.ok, message: outcome.message.slice(0, 200)})
      });
      if (response.ok || response.status === 409) return;
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 1500));
  }
}
function deviceRole() {
  const file = path.join(app.getPath('userData'), 'device-role.json');
  try { return JSON.parse(fs.readFileSync(file, 'utf8')).role === 'member' ? 'member' : 'owner'; }
  catch { return 'owner'; }
}
function saveDeviceRole(role) {
  const value = role === 'member' ? 'member' : 'owner';
  const file = path.join(app.getPath('userData'), 'device-role.json');
  fs.mkdirSync(path.dirname(file), {recursive: true});
  fs.writeFileSync(file, JSON.stringify({role: value}), {mode: 0o600});
  return value;
}
function devicePermissions() {
  const file = path.join(app.getPath('userData'), 'device-permissions.json');
  try {
    const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
    return {storage: saved.storage === true, checks: saved.checks === true};
  } catch { return {storage: false, checks: false}; }
}
function saveDevicePermissions(value) {
  const permissions = {storage: (value || {}).storage === true,
                       checks: (value || {}).checks === true};
  const file = path.join(app.getPath('userData'), 'device-permissions.json');
  fs.mkdirSync(path.dirname(file), {recursive: true});
  fs.writeFileSync(file, JSON.stringify(permissions), {mode: 0o600});
  return permissions;
}
function getDeviceId() {
  if (deviceId) return deviceId;
  const file = path.join(app.getPath('userData'), 'device-id.txt');
  try { deviceId = fs.readFileSync(file, 'utf8').trim(); } catch {}
  if (!/^[0-9a-f-]{36}$/.test(deviceId || '')) {
    deviceId = randomUUID();
    fs.mkdirSync(path.dirname(file), {recursive: true});
    fs.writeFileSync(file, deviceId, {flag: 'w', mode: 0o600});
  }
  return deviceId;
}
async function runRemoteCheck(task, origin) {
  if (!task || task.type !== 'library_check' || !/^[0-9a-f]{16}$/.test(task.id || '')) return;
  if (activeRemoteTasks.has(task.id)) return;
  const taskAccount = accountLink()?.onlineUser;
  activeRemoteTasks.add(task.id);
  const prior = taskCompletion(task.id);
  if (prior && typeof prior.ok === 'boolean' && typeof prior.message === 'string') {
    await acknowledgeRemoteTask(task, origin, prior).catch(() => {});
    activeRemoteTasks.delete(task.id);
    return;
  }
  let ok = false;
  let message = '';
  try {
    if (!siteOrigin) throw new Error('локальное приложение ещё не запущено');
    const cookies = await session.defaultSession.cookies.get({url: siteOrigin});
    const onlineCookies = await session.defaultSession.cookies.get({url: origin});
    if (!cookies.length || !onlineCookies.length || !(await linkedAccountsMatch()))
      throw new Error('связь аккаунтов потеряна — подключите сайт заново в настройках');
    const cookieHeader = cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ');
    const onlineCookieHeader = onlineCookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ');
    const response = await fetch(siteOrigin + '/api/library/sync', {
      method: 'POST', signal: AbortSignal.timeout(120000),
      headers: {'Content-Type': 'application/json', Cookie: cookieHeader}
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error || data.status !== 'started' || !/^[0-9a-f]{16}$/.test(data.task_id || ''))
      throw new Error(String(data.error || `сервер ответил ${response.status}`));
    setStatus('Сверка фонда по заданию с сайта выполняется…');
    const deadline = Date.now() + 45 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 4000));
      const statusResponse = await fetch(siteOrigin + '/api/desktop/local-task/' + data.task_id, {
        headers: {Cookie: cookieHeader}, signal: AbortSignal.timeout(7000)
      });
      const status = await statusResponse.json().catch(() => ({}));
      if (status.state === 'done') {
        ok = true;
        message = `Проверено книг: ${Number(status.books) || 0}, найдено: ${Number(status.found) || 0}`;
        break;
      }
      if (status.state === 'error' || status.state === 'missing')
        throw new Error(String(status.message || 'локальная сверка прервана'));
      await fetch(origin + '/api/desktop/devices', {
        method: 'POST', signal: AbortSignal.timeout(7000),
        headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1', Cookie: onlineCookieHeader},
        body: JSON.stringify({id: getDeviceId(), action: 'task_progress', task_id: task.id,
          progress: Math.max(0, Math.min(99, Number(status.progress) || 0))})
      }).catch(() => {});
    }
    if (!ok) throw new Error('превышено время ожидания сверки');
    if (accountLink()?.onlineUser !== taskAccount)
      message += '. Аккаунт сайта изменился; результат остался на компьютере';
    else if (devicePermissions().storage && !(await syncData()))
      message += '. Синхронизация библиотеки не удалась; повторите её в настройках';
  } catch (error) {
    message = error.message || String(error);
  }
  setStatus(ok ? 'Сверка фонда по заданию с сайта завершена' : `Задание сверки: ${message}`);
  const outcome = {ok, message: message.slice(0, 200)};
  try { rememberTaskCompletion(task.id, outcome); }
  catch (error) { setStatus(`Не удалось сохранить подтверждение задания: ${error.message}`); }
  if (accountLink()?.onlineUser === taskAccount)
    await acknowledgeRemoteTask(task, origin, outcome).catch(() => {});
  activeRemoteTasks.delete(task.id);
}

async function heartbeat(synced = false, localChange = false) {
  const requestPermissionRevision = permissionRevision;
  await Promise.allSettled([ONLINE].map(async origin => {
    const cookies = await session.defaultSession.cookies.get({url: origin});
    if (!cookies.length) return;
    if (origin === ONLINE) {
      if (!(await linkedAccountsMatch())) {
        if (accountLink()) setStatus('Связь аккаунтов потеряна. Подключите сайт заново в настройках.');
        return;
      }
    }
    const response = await fetch(origin + '/api/desktop/devices', {
      method: 'POST', signal: AbortSignal.timeout(7000),
      headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1',
        Cookie: cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')},
      body: JSON.stringify({id: getDeviceId(), version: DESKTOP_VERSION, bridge_version: 2, synced,
        local_change: localChange === true, permissions: devicePermissions(),
        role: deviceRole(),
        platform: process.platform, device_name: os.hostname() || ''})
    });
    if (!response.ok && response.status !== 401 && response.status !== 404)
      throw new Error(`Device heartbeat: ${response.status}`);
    const data = await response.json().catch(() => null);
    // Аккаунт заблокирован: сверки недоступны ни с сайта, ни из приложения.
    if (data && data.blocked) {
      setStatus(String(data.reason || 'Аккаунт заблокирован — сверки недоступны'));
      return;
    }
    // Устройство отключили в аккаунте: подтверждаем, стираем сессию и больше не синхронизируемся.
    if (data && data.revoked === true) {
      await fetch(origin + '/api/desktop/devices', {
        method: 'POST', signal: AbortSignal.timeout(7000),
        headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1',
          Cookie: cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')},
        body: JSON.stringify({id: getDeviceId(), action: 'revoke_ack'})
      }).catch(() => {});
      await session.defaultSession.clearStorageData({storages: ['cookies'], origin}).catch(() => {});
      if (siteOrigin) await session.defaultSession.clearStorageData({storages: ['cookies'], origin: siteOrigin}).catch(() => {});
      clearAccountLink();
      if (siteView && !siteView.webContents.isDestroyed() && siteOrigin)
        siteView.webContents.loadURL(siteOrigin + '/login?revoked=1');
      setStatus('Устройство отключено в аккаунте. Войдите заново.');
      return;
    }
    // Задание сверки с сайта: выполняем на этом устройстве.
    // Разрешения, изменённые в аккаунте на сайте, применяются здесь.
    const remote = data && data.permissions;
    if (requestPermissionRevision === permissionRevision && remote && (remote.storage !== devicePermissions().storage
                   || remote.checks !== devicePermissions().checks)) {
      saveDevicePermissions(remote);
      if (settingsWindow && !settingsWindow.isDestroyed())
        settingsWindow.webContents.send('desktop-permissions', devicePermissions());
    }
    if (data && data.role && data.role !== deviceRole()) saveDeviceRole(data.role);
    if (origin === ONLINE && data && data.task && devicePermissions().checks)
      runRemoteCheck(data.task, origin).catch(() => {});
  }));
}
let linkWindow = null;
function openLinkWindow() {
  // Вход в аккаунт настоящего сайта: куки остаются в сессии приложения,
  // после этого устройство регистрируется в аккаунте и появляется на /desktop.
  if (!window || window.isDestroyed()) return;
  if (activeRemoteTasks.size || syncing) {
    setStatus('Дождитесь окончания сверки или обмена данными перед сменой аккаунта сайта.');
    return;
  }
  if (linkWindow && !linkWindow.isDestroyed()) { linkWindow.focus(); return; }
  const parent = settingsWindow && !settingsWindow.isDestroyed() ? settingsWindow : window;
  linkWindow = new BrowserWindow({
    width: 540, height: 680, parent, modal: true, title: 'Вход в аккаунт сайта',
    autoHideMenuBar: true, backgroundColor: '#0b1710',
    webPreferences: {session: session.defaultSession, nodeIntegration: false,
                     contextIsolation: true, sandbox: true}
  });
  const loginOrigin = ONLINE;
  const openLogin = () => linkWindow && !linkWindow.isDestroyed() &&
    linkWindow.loadURL(loginOrigin + '/login?desktop_link=1');
  if (accountLink()) {
    (async () => {
      try {
        const cookies = await session.defaultSession.cookies.get({url: ONLINE});
        if (cookies.length) await fetch(ONLINE + '/api/desktop/unlink', {
          method: 'POST', signal: AbortSignal.timeout(7000),
          headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1',
            Cookie: cookies.map(c => `${c.name}=${c.value}`).join('; ')},
          body: JSON.stringify({id: getDeviceId()})
        });
      } catch {}
      await session.defaultSession.clearStorageData({storages: ['cookies'], origin: ONLINE}).catch(() => {});
      clearAccountLink();
      openLogin();
    })();
  } else openLogin();
  linkWindow.webContents.on('did-finish-load', async () => {
    try {
      if (!linkWindow || linkWindow.isDestroyed() ||
          new URL(linkWindow.webContents.getURL()).origin !== ONLINE || !siteOrigin) return;
      const [localUser, onlineUser] = await Promise.all([
        authenticatedUser(siteOrigin), authenticatedUser(ONLINE)
      ]);
      if (!localUser || !onlineUser) return;
      saveAccountLink(localUser, onlineUser);
      linkWindow.close();
      heartbeat(true).catch(() => {});
      setStatus(`Аккаунт сайта «${onlineUser}» подключён к локальному «${localUser}».`);
      if (siteView && !siteView.webContents.isDestroyed()) siteView.webContents.reload();
    } catch {}
  });
  linkWindow.on('closed', () => { linkWindow = null; });
}

function restoreMode() {
  // Always start with the bundled site. The published site can lag behind.
  mode = 'local';
}

function handleAppLink(raw) {
  try {
    const url = new URL(raw);
    if (url.protocol !== 'fsem:') return false;
    if (url.hostname === 'settings') { if (window && !window.isDestroyed()) openSettings(); return true; }
    if (url.hostname !== 'open') return false;
    const parts = url.pathname.split('/').filter(Boolean);
    const selected = parts.shift();
    if (!['local', 'online'].includes(selected)) return false;
    const destination = '/' + (parts.join('/') || 'app');
    mode = selected === 'online' && !versionInfo.onlineCompatible ? 'local' : selected;
    if (mode !== selected) setStatus('Обработка на сервере пока не подключена. Открыт интерфейс встроенного web.py.');
    pendingLink = destination;
    for (const target of [window, settingsWindow])
      if (target && !target.isDestroyed()) target.webContents.send('desktop-mode', mode);
    if (siteOrigin) navigate(destination);
    if (window && !window.isDestroyed()) { window.show(); window.focus(); }
    return true;
  } catch { return false; }
}

async function refreshVersions() {
  async function readVersion(origin) {
    const response = await fetch(origin + '/api/desktop/version?platform=' + RELEASE_PLATFORM,
      {signal: AbortSignal.timeout(7000)});
    if (response.status === 404) return 'старая версия';
    if (!response.ok) throw new Error(String(response.status));
    const data = await response.json();
    return data;
  }
  const [local, online] = await Promise.allSettled([
    siteOrigin ? readVersion(siteOrigin) : Promise.reject(new Error('запуск')),
    readVersion(ONLINE)
  ]);
  versionInfo = {
    desktop: DESKTOP_VERSION,
    local: local.status === 'fulfilled' ? (typeof local.value === 'string' ? local.value : local.value.web_version) : 'недоступно',
    online: online.status === 'fulfilled' ? (typeof online.value === 'string' ? online.value : online.value.web_version) : 'недоступно',
    // The remote reconciliation API is not wired to the bundled UI yet.
    onlineCompatible: false,
    latest: online.status === 'fulfilled' && typeof online.value === 'object' ? online.value.desktop_version : null,
    updateReady: online.status === 'fulfilled' && typeof online.value === 'object'
      && online.value.desktop_download_ready && newerVersion(online.value.desktop_version, DESKTOP_VERSION),
    updateUrl: online.status === 'fulfilled' && typeof online.value === 'object' ? online.value.download_url : '',
    updateSha256: online.status === 'fulfilled' && typeof online.value === 'object' ? online.value.sha256 : ''
  };
  for (const target of [window, settingsWindow])
    if (target && !target.isDestroyed()) target.webContents.send('desktop-versions', versionInfo);
  if (app.isPackaged && versionInfo.updateReady && versionInfo.updateUrl && versionInfo.updateSha256)
    downloadDesktopUpdate().catch(error => setStatus('Не удалось загрузить обновление: ' + error.message));
}

async function fileSha256(file) {
  const hash = createHash('sha256');
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

async function installDesktopUpdate() {
  if (!updatePackage || !fs.existsSync(updatePackage.path)) return;
  if (process.platform === 'win32') {
    spawn(updatePackage.path, [], {detached: true, stdio: 'ignore'}).unref();
    app.quit();
  } else if (process.platform === 'darwin') {
    const error = await shell.openPath(updatePackage.path);
    if (error) throw new Error(error);
    setStatus('Откройте образ и перенесите приложение в «Программы».');
  } else {
    fs.chmodSync(updatePackage.path, 0o755);
    shell.showItemInFolder(updatePackage.path);
    setStatus('Новая AppImage готова. Запустите её из открытой папки.');
  }
}

async function downloadDesktopUpdate() {
  if (updatePromise) return updatePromise;
  const info = {...versionInfo};
  if (!info.updateReady) return;
  if (updatePackage && updatePackage.version === info.latest) return;
  if (!/^[a-f0-9]{64}$/i.test(info.updateSha256 || '')) throw new Error('Нет контрольной суммы');
  const url = new URL(info.updateUrl, ONLINE);
  if (url.origin !== ONLINE) throw new Error('Недопустимый адрес обновления');
  updatePromise = (async () => {
    const folder = path.join(app.getPath('userData'), 'updates');
    fs.mkdirSync(folder, {recursive: true});
    const ext = process.platform === 'win32' ? '.exe' : process.platform === 'darwin' ? '.dmg' : '.AppImage';
    const file = path.join(folder, 'Pomoshchnik-bibliotekarya-' + info.latest + ext);
    if (!fs.existsSync(file) || await fileSha256(file) !== info.updateSha256.toLowerCase()) {
      const tmp = file + '.part';
      setStatus('Загружаем обновление приложения ' + info.latest + '…');
      try {
        const response = await fetch(url, {signal: AbortSignal.timeout(15 * 60 * 1000)});
        if (!response.ok || !response.body) throw new Error('HTTP ' + response.status);
        await pipeline(Readable.fromWeb(response.body), fs.createWriteStream(tmp));
        if (await fileSha256(tmp) !== info.updateSha256.toLowerCase())
          throw new Error('Контрольная сумма не совпала');
        if (fs.existsSync(file)) fs.unlinkSync(file);
        fs.renameSync(tmp, file);
      } catch (error) {
        if (fs.existsSync(tmp)) fs.unlinkSync(tmp);
        throw error;
      }
    }
    updatePackage = {version: info.latest, path: file};
    setStatus('Обновление ' + info.latest + ' готово к установке.');
    versionInfo.updateDownloaded = true;
    if (settingsWindow && !settingsWindow.isDestroyed())
      settingsWindow.webContents.send('desktop-versions', versionInfo);
    if (updatePromptedVersion !== info.latest && window && !window.isDestroyed()) {
      updatePromptedVersion = info.latest;
      const action = process.platform === 'win32' ? 'Установить' : 'Открыть файл';
      const choice = await dialog.showMessageBox(window, {
        type: 'info', title: 'Обновление приложения',
        message: 'Версия ' + info.latest + ' загружена и проверена.',
        buttons: [action, 'Позже'], defaultId: 0, cancelId: 1
      });
      if (choice.response === 0) await installDesktopUpdate();
    }
  })().finally(() => { updatePromise = null; });
  return updatePromise;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = createServer();
    probe.once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const port = probe.address().port;
      probe.close(() => resolve(port));
    });
  });
}
function isLocalSite(raw) {
  try { return new URL(raw).origin === siteOrigin; } catch { return false; }
}
function isAppUrl(raw) {
  return isLocalSite(raw);
}
function landingToApp(raw) {
  try {
    if (!isAppUrl(raw)) return null;
    const u = new URL(raw);
    if (u.pathname === '/' || u.pathname === '') return u.origin + '/app';
  } catch {}
  return null;
}
function navigate(destination = '/desktop') {
  if (typeof destination !== 'string' || !/^\/[a-z0-9/_-]*$/i.test(destination) || destination.startsWith('//')) return;
  // В приложении главная страница («/») не показывается — сразу вход или рабочая часть.
  if (destination === '/' || destination === '') destination = '/app';
  if (!siteView || !siteOrigin) { pendingLink = destination; return; }
  // Both processing modes render the same bundled web.py page.
  siteView.webContents.loadURL(siteOrigin + destination);
}
async function snapshotRequest(origin, method = 'GET', body) {
  const cookies = await session.defaultSession.cookies.get({url: origin});
  const headers = {'Cookie': cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')};
  if (method === 'POST') {
    headers['Content-Type'] = 'application/json';
    headers['X-Desktop-Sync'] = '1';
  }
  const response = await fetch(origin + '/api/desktop/snapshot', {
    method, headers, body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(15000)
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || (response.status === 404
    ? 'Обновите сервер сайта: API синхронизации ещё не опубликовано'
    : `Сервер ответил ${response.status}`));
  return result;
}
function mergeSnapshots(local, online) {
  if (!local.user || !online.user) throw new Error('Войдите в приложение и в аккаунт сайта');
  const merged = {};
  const stable = value => JSON.stringify(value, (_key, item) => {
    if (item && !Array.isArray(item) && typeof item === 'object')
      return Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b)));
    return item;
  });
  const checkFields = ['status_fsem', 'fsem_score', 'fsem_matches', 'fsem_phrases', 'checked_at'];
  const mergeBook = (old, item) => {
    const ordinary = value => Object.fromEntries(Object.entries(value).filter(([key]) =>
      !checkFields.includes(key) && key !== 'updated_at'));
    if (stable(ordinary(old)) !== stable(ordinary(item))) return null;
    const newer = String(item.checked_at || '') >= String(old.checked_at || '') ? item : old;
    return {...old, ...Object.fromEntries(checkFields.filter(key => key in newer).map(key => [key, newer[key]])),
      updated_at: String(item.updated_at || '') >= String(old.updated_at || '') ? item.updated_at : old.updated_at};
  };
  for (const kind of ['books', 'readers', 'loans']) {
    if (!Array.isArray(local[kind]) || !Array.isArray(online[kind])) throw new Error('Сервер вернул некорректные данные');
    const indexed = new Map();
    for (const item of local[kind]) indexed.set(item.id, item);
    for (const item of online[kind]) {
      const old = indexed.get(item.id);
      if (old && stable(old) !== stable(item)) {
        const mergedBook = kind === 'books' ? mergeBook(old, item) : null;
        if (!mergedBook) throw new Error(`Есть конфликт в разделе «${kind}». Данные не изменены`);
        indexed.set(item.id, mergedBook);
      } else indexed.set(item.id, item);
    }
    merged[kind] = [...indexed.values()];
  }
  return merged;
}
let syncing = false;
async function syncData() {
  if (syncing) { setStatus('Синхронизация уже выполняется'); return false; }
  if (!siteOrigin) return false;
  await heartbeat().catch(() => {});
  if (!(await linkedAccountsMatch().catch(() => false))) {
    setStatus('Сначала подключите аккаунт сайта в настройках приложения');
    return false;
  }
  if (!devicePermissions().storage) {
    setStatus('Синхронизация с сайтом выключена в разрешениях устройства');
    return false;
  }
  syncing = true;
  setStatus('Проверка локальных и серверных данных…');
  try {
    const [local, online] = await Promise.all([
      snapshotRequest(siteOrigin), snapshotRequest(ONLINE)
    ]);
    const link = accountLink();
    if (!link || local.user !== link.localUser || online.user !== link.onlineUser)
      throw new Error('Связь аккаунтов изменилась. Подключите сайт заново');
    const merged = mergeSnapshots(local, online);
    await snapshotRequest(ONLINE, 'POST', {...merged, user: online.user});
    await snapshotRequest(siteOrigin, 'POST', {...merged, user: local.user});
    heartbeat(true).catch(() => {});
    setStatus(`Синхронизировано: ${merged.books.length} книг, ${merged.readers.length} читателей, ${merged.loans.length} выдач`);
    return true;
  } catch (error) {
    setStatus(`Синхронизация: ${error.message}`);
    return false;
  } finally { syncing = false; }
}
function sizeSite() {
  if (!window || !siteView) return;
  const [width, height] = window.getContentSize();
  siteView.setBounds({x: 0, y: BAR_HEIGHT, width, height: Math.max(0, height - BAR_HEIGHT)});
}
function setStatus(message) {
  currentStatus = message;
  for (const target of [window, settingsWindow])
    if (target && !target.isDestroyed()) target.webContents.send('desktop-status', message);
}
function showStartupError(error) {
  const detail = String(error && error.message || 'Неизвестная ошибка').slice(0, 240)
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
  const page = `<!doctype html><html lang="ru"><meta charset="utf-8"><style>
    body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1710;color:#e8f4eb;font:14px 'Segoe UI',Arial,sans-serif}
    main{max-width:520px;padding:36px;border:1px solid #294535;border-radius:18px;background:#12231a}
    h1{font-size:22px;margin:0 0 12px}p{color:#a7c2ad;line-height:1.6;margin:0 0 12px}
    small{color:#87a691;overflow-wrap:anywhere}
  </style><main><h1>Не удалось запустить приложение</h1>
    <p>Закройте окно и откройте приложение снова. Если ошибка повторится, сохраните её текст для диагностики.</p>
    <small>${detail}</small></main></html>`;
  if (siteView && !siteView.webContents.isDestroyed())
    siteView.webContents.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(page)).catch(() => {});
  setStatus('Ошибка запуска: ' + String(error && error.message || 'неизвестная ошибка'));
}
function syncTheme() {
  if (!siteLoaded || themeSyncPending || !siteView || siteView.webContents.isDestroyed()) return;
  themeSyncPending = true;
  siteView.webContents.executeJavaScript("document.documentElement.getAttribute('data-theme') || 'green'", true)
    .then(theme => {
      currentTheme = ['green', 'dark', 'light'].includes(theme) ? theme : 'green';
      if (window && !window.isDestroyed()) {
        const colors = {green: ['#0b1710', '#e8f4eb'], dark: ['#101820', '#e8eef5'], light: ['#ffffff', '#111d15']};
        const [color, symbolColor] = colors[currentTheme];
        window.setTitleBarOverlay({color, symbolColor, height: BAR_HEIGHT});
      }
      for (const target of [window, settingsWindow])
        if (target && !target.isDestroyed()) target.webContents.send('desktop-theme', currentTheme);
    })
    .catch(() => {}).finally(() => { themeSyncPending = false; });
}
function waitForServer(url, child) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + 90000;
    child.once('error', reject);
    child.once('exit', code => reject(new Error(`локальный сервер завершился (код ${code})`)));
    const check = () => {
      if (child.exitCode !== null || child.killed) return reject(new Error('локальный сервер завершился'));
      if (Date.now() > deadline) return reject(new Error('превышено время запуска локального сервера'));
      http.get(url, response => {
        response.resume();
        if (response.statusCode >= 200 && response.statusCode < 400) resolve();
        else setTimeout(check, 350);
      })
        .on('error', () => setTimeout(check, 350));
    };
    check();
  });
}
async function startSite() {
  const port = await freePort();
  siteOrigin = `http://127.0.0.1:${port}`;
  const bundled = app.isPackaged && fs.existsSync(BACKEND_EXE);
  const backendEnv = {...process.env, APP_PORT: String(port), FSEM_DESKTOP: '1',
    FSEM_DESKTOP_DATA_ROOT: ROOT, PYTHONIOENCODING: 'utf-8',
    FSEM_DATA_FOLDER: path.join(app.getPath('userData'), 'local-data'),
    FSEM_LOGO_FOLDER: path.join(ROOT, 'data/logo')};
  server = spawn(bundled ? BACKEND_EXE : 'python', bundled ? [] : ['web.py'], {
    cwd: ROOT, env: backendEnv,
    windowsHide: true, stdio: 'ignore'
  });
  server.once('error', () => setStatus('Не удалось запустить Python. Проверьте установку Python.'));
  setTimeout(() => { if (!siteView.webContents.getURL()) setStatus('Локальный сервер запускается дольше обычного…'); }, 12000);
  await waitForServer(siteOrigin + '/api/desktop/version?platform=' + RELEASE_PLATFORM, server);
  if (!window || window.isDestroyed()) return;
  setStatus('');
  navigate(pendingLink || '/app');
  pendingLink = null;
  refreshVersions().catch(() => {});
}
function createWindow() {
  window = new BrowserWindow({
    width: 1280, height: 850, minWidth: 800, minHeight: 600,
    title: 'Помощник библиотекаря', icon: path.join(ROOT, 'data/logo/themes/green.png'),
    backgroundColor: '#0b1710', frame: true, titleBarStyle: 'hidden',
    titleBarOverlay: {color: '#0b1710', symbolColor: '#e8f4eb', height: BAR_HEIGHT}, show: false,
    webPreferences: {preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true, sandbox: true}
  });
  window.loadFile(path.join(__dirname, 'shell.html'));
  window.once('ready-to-show', () => {
    window.show();
    window.webContents.send('desktop-mode', mode);
    window.webContents.send('desktop-status', currentStatus);
  });
  siteView = new WebContentsView({webPreferences: {preload: path.join(__dirname, 'site-preload.cjs'),
    nodeIntegration: false, contextIsolation: true, sandbox: true}});
  window.contentView.addChildView(siteView);
  sizeSite();
  window.on('resize', sizeSite);
  siteView.webContents.on('did-start-loading', () => { siteLoaded = false; });
  siteView.webContents.on('dom-ready', () => {
    siteLoaded = true;
    siteView.webContents.insertCSS(desktopSiteCSS).catch(() => {});
    siteView.webContents.executeJavaScript(`
      // Подвал сайта в приложении не нужен: убираем его из разметки, а не только скрываем.
      document.querySelectorAll('.site-footer, .lp-footer, footer').forEach(el => el.remove());
      const bottom = document.querySelector('.nav-section.nav-bottom');
      if (bottom) {
        if (!bottom.querySelector('a[href="fsem://settings"]')) {
          const link = document.createElement('a');
          link.href = 'fsem://settings'; link.className = 'nav-link';
          link.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 21v-7m0-4V3m8 18v-9m0-4V3m8 18v-5m0-4V3M2 14h4m4-6h4m4 8h4"/></svg><span>Настройки</span>';
          bottom.prepend(link);
        }
        const sidebar = bottom.closest('.nav-sidebar');
        if (sidebar && !sidebar.querySelector('.desktop-presence')) {
          const badge = document.createElement('div'); badge.className = 'desktop-presence';
          badge.textContent = ${JSON.stringify(mode)} === 'local' ? 'На этом устройстве' : 'На сайте';
          sidebar.insertBefore(badge, bottom);
        }
      }
      if (location.pathname === '/login') {
        const hint = document.querySelector('.hint-box');
        if (hint && hint.textContent.trim().startsWith('Что это?')) hint.remove();
      }
    `).catch(() => {});
    syncTheme();
  });
  siteView.webContents.on('did-finish-load', syncTheme);
  if (process.env.FSEM_DEBUG_STATS) {
    siteView.webContents.on('console-message', (_event, level, message) => {
      if (level >= 2) console.error('SITE:', message);
    });
  }
  siteView.webContents.setWindowOpenHandler(({url}) => {
    if (handleAppLink(url)) return {action: 'deny'};
    const landing = landingToApp(url);
    if (landing) { siteView.webContents.loadURL(landing); return {action: 'deny'}; }
    if (isAppUrl(url)) siteView.webContents.loadURL(url);
    else if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return {action: 'deny'};
  });
  siteView.webContents.on('will-navigate', (event, url) => {
    if (handleAppLink(url)) { event.preventDefault(); return; }
    const landing = landingToApp(url);
    if (landing) { event.preventDefault(); siteView.webContents.loadURL(landing); return; }
    if (isAppUrl(url)) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
  });
  const timer = setInterval(syncTheme, 1200);
  window.on('closed', () => clearInterval(timer));
  startSite().catch(showStartupError);
}
function toggleSidebar() {
  if (!siteView || siteView.webContents.isDestroyed()) return;
  siteView.webContents.executeJavaScript(`(function(){
    var body = document.body, nav = document.getElementById('navSidebar');
    if (window.innerWidth > 900) {
      var collapsed = body.classList.toggle('sb-collapsed');
      try { localStorage.setItem('fsem_sb_collapsed', collapsed ? '1' : '0'); } catch (e) {}
    } else if (nav) {
      nav.classList.toggle('open');
      var backdrop = document.getElementById('navBackdrop');
      if (backdrop) backdrop.classList.toggle('show');
    }
  })();`).catch(() => {});
}
function openSettings() {
  if (settingsWindow && !settingsWindow.isDestroyed()) { settingsWindow.focus(); return; }
  settingsWindow = new BrowserWindow({
    parent: window, modal: true, width: 500, height: 680, resizable: false,
    title: 'Настройки — Помощник библиотекаря', frame: true,
    backgroundColor: '#0b1710', show: false,
    webPreferences: {preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true, sandbox: true}
  });
  settingsWindow.loadFile(path.join(__dirname, 'settings.html'));
  settingsWindow.once('ready-to-show', () => {
    settingsWindow.show();
    settingsWindow.webContents.send('desktop-theme', currentTheme);
    settingsWindow.webContents.send('desktop-mode', mode);
    settingsWindow.webContents.send('desktop-status', currentStatus);
    settingsWindow.webContents.send('desktop-versions', versionInfo);
    settingsWindow.webContents.send('desktop-permissions', devicePermissions());
    refreshVersions().catch(() => {});
  });
  settingsWindow.on('closed', () => { settingsWindow = null; });
}
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) app.quit();
else app.on('second-instance', (_event, argv) => {
  const link = argv.find(arg => arg.startsWith('fsem://'));
  if (link) handleAppLink(link);
  else if (window && !window.isDestroyed()) { window.show(); window.focus(); }
});
app.whenReady().then(() => {
  if (!gotLock) return;
  restoreMode();
  if (fs.existsSync(BACKEND_EXE))
    app.setAsDefaultProtocolClient('fsem');
  const startupLink = process.argv.find(arg => arg.startsWith('fsem://'));
  if (startupLink) handleAppLink(startupLink);
  ipcMain.on('window-action', (_event, action) => {
    if (!window || window.isDestroyed()) return;
    if (action === 'minimize') window.minimize();
    if (action === 'maximize') window.isMaximized() ? window.unmaximize() : window.maximize();
    if (action === 'close') window.close();
    if (action === 'sidebar') toggleSidebar();
  });
  ipcMain.on('desktop-navigate', (_event, destination) => navigate(destination));
  ipcMain.handle('desktop-sync', syncData);
ipcMain.handle('desktop-logout', async () => {
  // Полный выход: стираем сессионные cookie и показываем страницу входа.
  for (const origin of [ONLINE, siteOrigin].filter(Boolean)) {
    await session.defaultSession.clearStorageData({storages: ['cookies'], origin}).catch(() => {});
  }
  clearAccountLink();
  if (siteView && !siteView.webContents.isDestroyed()) siteView.webContents.loadURL(siteOrigin + '/login');
  setStatus('Вы вышли из аккаунта на этом устройстве.');
  return true;
});
  ipcMain.handle('desktop-get-permissions', () => devicePermissions());
  ipcMain.handle('desktop-set-permissions', (_event, value) => {
    permissionRevision++;
    const permissions = saveDevicePermissions(value || {});
    heartbeat(false, true).catch(() => {});
    return permissions;
  });
  ipcMain.handle('desktop-get-role', () => deviceRole());
  ipcMain.handle('desktop-set-role', (_event, role) => {
    const value = saveDeviceRole(role);
    heartbeat(false, true).catch(() => {});
    return value;
  });
  ipcMain.on('desktop-settings', openSettings);
  ipcMain.handle('desktop-notify', (event, payload) => {
    if (!siteView || event.sender !== siteView.webContents || !Notification.isSupported()) return false;
    const title = String(payload?.title || 'Помощник библиотекаря').slice(0, 100);
    const body = String(payload?.body || '').slice(0, 300);
    const notice = new Notification({title, body});
    notice.on('click', () => { if (window && !window.isDestroyed()) { window.show(); window.focus(); } });
    notice.show();
    return true;
  });
  ipcMain.on('desktop-settings-close', () => { if (settingsWindow) settingsWindow.close(); });
  ipcMain.on('desktop-check-versions', () => refreshVersions().catch(() => {}));
  ipcMain.on('desktop-download-update', () => {
    if (updatePackage && updatePackage.version === versionInfo.latest)
      installDesktopUpdate().catch(error => setStatus('Не удалось открыть обновление: ' + error.message));
    else if (versionInfo.updateReady)
      downloadDesktopUpdate().catch(error => setStatus('Не удалось загрузить обновление: ' + error.message));
  });
  ipcMain.on('desktop-mode', (_event, selected) => {
    if (!['local', 'online'].includes(selected)) return;
    if (selected === 'online' && !versionInfo.onlineCompatible) {
      setStatus('Обработка на сервере пока не подключена. Интерфейс всегда загружается из встроенного web.py.');
      return;
    }
    mode = selected;
    for (const target of [window, settingsWindow])
      if (target && !target.isDestroyed()) target.webContents.send('desktop-mode', mode);
    navigate('/desktop');
  });
  ipcMain.on('desktop-open-data', () => shell.openPath(path.join(app.getPath('userData'), 'local-data')));
ipcMain.on('desktop-link-site', openLinkWindow);
ipcMain.handle('desktop-unlink-site', async () => {
  if (activeRemoteTasks.size || syncing)
    throw new Error('Дождитесь окончания сверки или обмена данными перед отключением сайта');
  const link = accountLink();
  if (link) {
    try {
      const cookies = await session.defaultSession.cookies.get({url: ONLINE});
      if (cookies.length) await fetch(ONLINE + '/api/desktop/unlink', {
        method: 'POST', signal: AbortSignal.timeout(7000),
        headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1',
          Cookie: cookies.map(c => `${c.name}=${c.value}`).join('; ')},
        body: JSON.stringify({id: getDeviceId()})
      });
    } catch {}
  }
  await session.defaultSession.clearStorageData({storages: ['cookies'], origin: ONLINE}).catch(() => {});
  clearAccountLink();
  setStatus('Сайт отключён. Локальная библиотека и вход в приложение сохранены.');
  return true;
});
const REMOTE_ALLOWED = new Set(['/api/desktop/devices', '/api/desktop/revoke', '/api/desktop/task',
  '/api/desktop/permissions', '/api/desktop/browser_access', '/api/profile/sessions',
  '/api/profile/session_close', '/api/profile/session_permission']);
async function remoteTarget() {
  if (!(await linkedAccountsMatch().catch(() => false))) return null;
  const cookies = await session.defaultSession.cookies.get({url: ONLINE}).catch(() => []);
  return cookies.length ? {origin: ONLINE, cookies} : null;
}
ipcMain.handle('desktop-remote', async (_event, request) => {
  // Запросы к сайту от имени приложения: только разрешённые адреса и обычные методы.
  const path = String((request && request.path) || '');
  const method = (request && request.method) === 'POST' ? 'POST' : 'GET';
  if (!REMOTE_ALLOWED.has(path.split('?')[0])) return {ok: false, error: 'Недопустимый адрес'};
  const target = await remoteTarget();
  if (!target) return {ok: false, error: accountLink()
    ? 'Нет связи с сайтом или вход изменился. Проверьте подключение в настройках.'
    : 'Сначала подключите аккаунт сайта в настройках.'};
  const {origin, cookies} = target;
  try {
    const response = await fetch(origin + path, {
      method, signal: AbortSignal.timeout(15000),
      headers: {'Content-Type': 'application/json',
        Cookie: cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')},
      body: method === 'POST' ? JSON.stringify((request && request.body) || {}) : undefined
    });
    const data = await response.json().catch(() => null);
    return {ok: response.ok, status: response.status, data};
  } catch (error) {
    return {ok: false, error: error.message || 'Нет связи с сайтом'};
  }
});
ipcMain.handle('desktop-site-state', async () => {
  const link = accountLink();
  if (!link) return {linked: false, reason: 'not_linked'};
  try {
    if (!(await linkedAccountsMatch()))
      return {linked: false, reason: 'session_changed', account: link.onlineUser};
  } catch {
    return {linked: false, offline: true, account: link.onlineUser};
  }
  const target = await remoteTarget();
  if (!target) return {linked: false, reason: 'session_changed', account: link.onlineUser};
  try {
    const response = await fetch(target.origin + '/api/desktop/devices', {
      signal: AbortSignal.timeout(6000),
      headers: {Cookie: target.cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')}
    });
    return {linked: response.ok, account: link.onlineUser, localAccount: link.localUser};
  } catch {
    return {linked: false, offline: true, account: link.onlineUser};
  }
});
  const presenceTimer = setInterval(() => heartbeat().catch(() => {}), 15000);
  setTimeout(() => heartbeat().catch(() => {}), 4000);
  app.on('before-quit', () => clearInterval(presenceTimer));
  createWindow();
});
app.on('before-quit', () => { if (server && !server.killed) server.kill(); });
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });

function setupAutoUpdater() {
  if (!app.isPackaged) return;
  setInterval(() => refreshVersions().catch(() => {}), 30 * 60 * 1000);
}
app.whenReady().then(() => {
  setupAutoUpdater();
});
