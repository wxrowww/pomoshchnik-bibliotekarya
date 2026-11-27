const {app, BrowserWindow, WebContentsView, ipcMain, session, shell} = require('electron');
const {spawn} = require('child_process');
const {createServer} = require('net');
const http = require('http');
const path = require('path');
const fs = require('fs');
const {randomUUID} = require('crypto');
const ROOT = path.resolve(__dirname, '../..');
const ONLINE = 'https://sverka-fsem.ru';
const BACKEND_EXE = path.join(ROOT, 'desktop_app/backend_bin/FSEMBackend.exe');
const DESKTOP_VERSION = require('./package.json').version;
const BAR_HEIGHT = 48;
const desktopSiteCSS = `
  #__cookieBanner, #aiFab, .site-footer, .nav-tariff-info,
  .nav-sidebar a[href="/tariff"], .nav-sidebar .desktop-open-link,
  .nav-sidebar a[href="/messenger"], .nav-sidebar a[href="/notifications"],
  .nav-sidebar a[href="/faq"], .demo-sb-badge { display: none !important; }
  .nav-brand-row { display: none !important; }
  .nav-sidebar { background: var(--bg-1, #101b16) !important; }
  .nav-section.nav-top { padding: 18px 10px !important; gap: 4px !important; }
  .nav-sidebar .sb-title { padding-left: 12px !important; }
  .nav-sidebar .nav-link { border-radius: 10px !important; min-height: 41px; }
  .nav-sidebar .nav-link.active { box-shadow: none !important; }
  .desktop-presence { margin: auto 12px 8px; padding: 10px 12px; border: 1px solid var(--line);
    border-radius: 10px; color: var(--fg-2); font-size: 12px; display: flex; align-items: center; gap: 9px; }
  .desktop-presence::before { content: ''; width: 7px; height: 7px; flex: none; border-radius: 50%; background: #68c58a; }
  @media (min-width: 901px) {
    .nav-sidebar { width: 226px !important; }
    body.has-sidebar { padding-left: 226px !important; }
  }
  .lp-header .lp-brand { display: none !important; }
  .lp-header .lp-nav { justify-content: space-between !important; }
  .d-memo { display: none !important; }
  .desktop-dash { max-width: 1120px !important; padding: 28px 30px 48px !important; }
  .desktop-dash .d-hero { min-height: 0; padding: 2px 0 22px !important; margin-bottom: 18px !important;
    background: none !important; border: 0 !important; box-shadow: none !important; }
  .desktop-dash .d-hero h1 { font-size: 27px; }
  .desktop-dash .d-stats { grid-template-columns: repeat(2, minmax(0, 1fr)) !important; margin-bottom: 28px; }
  .desktop-dash .d-stat, .desktop-dash .d-mode, .desktop-dash .d-panel {
    background: var(--bg-1) !important; box-shadow: none !important; border-radius: 14px !important; }
  .desktop-dash .d-mode { min-height: 142px !important; }
  .ac-grid2 { grid-template-columns: minmax(0, 1fr) !important; }
  .ac-wrap { max-width: 1100px !important; padding: 24px 26px 64px !important; }
  .ac-top { padding-right: 0 !important; margin-bottom: 20px !important; }
  .ac-stats { grid-template-columns: repeat(3, minmax(0, 1fr)) !important; gap: 12px !important; }
  .ac-stat { min-height: 86px; border-radius: 12px !important; }
  .ac-panel { border-radius: 14px !important; }
  .ac-panel:not([style*="padding:0"]) { padding: 20px !important; }
  .ac-chart > svg { display: block; width: 100%; max-width: 720px; height: auto; margin-inline: auto; }
  body:has(.ac-wrap) #aiFab { display: none !important; }
  body:has(.setup-wrap) #aiFab { display: none !important; }
  body:has(.setup-wrap) .setup-wrap { padding-bottom: 150px !important; }
  @media (max-width: 850px) {
    .desktop-dash { padding: 20px 16px 40px !important; }
    .ac-wrap { padding: 16px 14px 40px !important; }
    .ac-stats { grid-template-columns: repeat(2, minmax(0, 1fr)) !important; }
    .ac-panel:not([style*="padding:0"]) { padding: 15px !important; }
  }
  html { scroll-behavior: auto !important; }
  html::-webkit-scrollbar, body::-webkit-scrollbar { width: 8px; }
  html::-webkit-scrollbar-track, body::-webkit-scrollbar-track { background: var(--bg-0, #0b1710); }
  html::-webkit-scrollbar-thumb, body::-webkit-scrollbar-thumb { background: var(--line-strong, #36513f); border-radius: 8px; }
`;
let window, settingsWindow, siteView, server, siteOrigin;
let siteLoaded = false;
let themeSyncPending = false;
let mode = 'local';
let currentTheme = 'green';
let currentStatus = '';
let versionInfo = {desktop: DESKTOP_VERSION, local: 'загрузка…', online: 'не проверено', updateReady: false};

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
async function heartbeat(synced = false) {
  const cookies = await session.defaultSession.cookies.get({url: ONLINE});
  if (!cookies.length) return;
  const response = await fetch(ONLINE + '/api/desktop/devices', {
    method: 'POST', signal: AbortSignal.timeout(7000),
    headers: {'Content-Type': 'application/json', 'X-Desktop-Device': '1',
      Cookie: cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')},
    body: JSON.stringify({id: getDeviceId(), version: DESKTOP_VERSION, synced})
  });
  if (!response.ok && response.status !== 401 && response.status !== 404)
    throw new Error(`Device heartbeat: ${response.status}`);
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
    mode = selected;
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
    const response = await fetch(origin + '/api/desktop/version', {signal: AbortSignal.timeout(7000)});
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
    latest: online.status === 'fulfilled' && typeof online.value === 'object' ? online.value.desktop_version : null,
    updateReady: online.status === 'fulfilled' && typeof online.value === 'object'
      && online.value.desktop_download_ready && newerVersion(online.value.desktop_version, DESKTOP_VERSION)
  };
  for (const target of [window, settingsWindow])
    if (target && !target.isDestroyed()) target.webContents.send('desktop-versions', versionInfo);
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
  try { return [siteOrigin, ONLINE].includes(new URL(raw).origin); } catch { return false; }
}
function navigate(destination = '/app') {
  if (typeof destination !== 'string' || !/^\/[a-z0-9/_-]*$/i.test(destination) || destination.startsWith('//')) return;
  if (!siteView || !siteOrigin) { pendingLink = destination; return; }
  siteView.webContents.loadURL((mode === 'local' ? siteOrigin : ONLINE) + destination);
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
  if (!local.user || local.user !== online.user) throw new Error('Войдите в один и тот же аккаунт на устройстве и онлайн');
  const merged = {user: local.user};
  const stable = value => JSON.stringify(value, (_key, item) => {
    if (item && !Array.isArray(item) && typeof item === 'object')
      return Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b)));
    return item;
  });
  for (const kind of ['books', 'readers', 'loans']) {
    if (!Array.isArray(local[kind]) || !Array.isArray(online[kind])) throw new Error('Сервер вернул некорректные данные');
    const indexed = new Map();
    for (const item of local[kind]) indexed.set(item.id, item);
    for (const item of online[kind]) {
      const old = indexed.get(item.id);
      if (old && stable(old) !== stable(item))
        throw new Error(`Есть конфликт в разделе «${kind}». Данные не изменены`);
      indexed.set(item.id, item);
    }
    merged[kind] = [...indexed.values()];
  }
  return merged;
}
let syncing = false;
async function syncData() {
  if (syncing || !siteOrigin) return;
  syncing = true;
  setStatus('Проверка локальных и серверных данных…');
  try {
    const [local, online] = await Promise.all([
      snapshotRequest(siteOrigin), snapshotRequest(ONLINE)
    ]);
    const merged = mergeSnapshots(local, online);
    await snapshotRequest(ONLINE, 'POST', merged);
    await snapshotRequest(siteOrigin, 'POST', merged);
    heartbeat(true).catch(() => {});
    setStatus(`Синхронизировано: ${merged.books.length} книг, ${merged.readers.length} читателей, ${merged.loans.length} выдач`);
  } catch (error) {
    setStatus(`Синхронизация: ${error.message}`);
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
      for (const target of [window, settingsWindow])
        if (target && !target.isDestroyed()) target.webContents.send('desktop-theme', currentTheme);
    })
    .catch(() => {}).finally(() => { themeSyncPending = false; });
}
function waitForServer(url, child) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + 90000;
    const check = () => {
      if (child.exitCode !== null || child.killed) return reject(new Error('локальный сервер завершился'));
      if (Date.now() > deadline) return reject(new Error('превышено время запуска локального сервера'));
      http.get(url, response => { response.resume(); resolve(); })
        .on('error', () => setTimeout(check, 350));
    };
    check();
  });
}
async function startSite() {
  const port = await freePort();
  siteOrigin = `http://127.0.0.1:${port}`;
  const bundled = fs.existsSync(BACKEND_EXE);
  const backendEnv = {...process.env, APP_PORT: String(port), FSEM_DESKTOP: '1',
    FSEM_DESKTOP_DATA_ROOT: ROOT, PYTHONIOENCODING: 'utf-8'};
  if (bundled) {
    backendEnv.FSEM_DATA_FOLDER = path.join(app.getPath('userData'), 'local-data');
    backendEnv.FSEM_LOGO_FOLDER = path.join(ROOT, 'data/logo');
  }
  server = spawn(bundled ? BACKEND_EXE : 'python', bundled ? [] : ['web.py'], {
    cwd: ROOT, env: backendEnv,
    windowsHide: true, stdio: 'ignore'
  });
  server.once('error', () => setStatus('Не удалось запустить Python. Проверьте установку Python.'));
  setTimeout(() => { if (!siteView.webContents.getURL()) setStatus('Локальный сервер запускается дольше обычного…'); }, 12000);
  await waitForServer(siteOrigin + '/favicon.ico', server);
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
    backgroundColor: '#0b1710', frame: false, show: false,
    webPreferences: {preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true, sandbox: true}
  });
  window.loadFile(path.join(__dirname, 'shell.html'));
  window.once('ready-to-show', () => { window.show(); window.webContents.send('desktop-mode', mode); });
  siteView = new WebContentsView({webPreferences: {nodeIntegration: false, contextIsolation: true, sandbox: true}});
  window.contentView.addChildView(siteView);
  sizeSite();
  window.on('resize', sizeSite);
  siteView.webContents.on('did-start-loading', () => { siteLoaded = false; });
  siteView.webContents.on('dom-ready', () => {
    siteLoaded = true;
    siteView.webContents.insertCSS(desktopSiteCSS).catch(() => {});
    siteView.webContents.executeJavaScript(`
      try { localStorage.setItem('fsem_sb_collapsed', '0'); } catch (_) {}
      document.body.classList.remove('sb-collapsed');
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
    if (isAppUrl(url)) siteView.webContents.loadURL(url);
    else if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return {action: 'deny'};
  });
  siteView.webContents.on('will-navigate', (event, url) => {
    if (handleAppLink(url)) { event.preventDefault(); return; }
    if (isAppUrl(url)) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
  });
  const timer = setInterval(syncTheme, 1200);
  window.on('closed', () => clearInterval(timer));
  startSite().catch(showStartupError);
}
function openSettings() {
  if (settingsWindow && !settingsWindow.isDestroyed()) { settingsWindow.focus(); return; }
  settingsWindow = new BrowserWindow({
    parent: window, modal: true, width: 460, height: 560, resizable: false,
    title: 'Настройки — Помощник библиотекаря', frame: false,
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
  });
  ipcMain.on('desktop-navigate', (_event, destination) => navigate(destination));
  ipcMain.on('desktop-sync', syncData);
  ipcMain.on('desktop-settings', openSettings);
  ipcMain.on('desktop-settings-close', () => { if (settingsWindow) settingsWindow.close(); });
  ipcMain.on('desktop-check-versions', () => refreshVersions().catch(() => {}));
  ipcMain.on('desktop-download-update', () => {
    if (versionInfo.updateReady) shell.openExternal(ONLINE + '/desktop/download');
  });
  ipcMain.on('desktop-mode', (_event, selected) => {
    if (!['local', 'online'].includes(selected)) return;
    mode = selected;
    for (const target of [window, settingsWindow])
      if (target && !target.isDestroyed()) target.webContents.send('desktop-mode', mode);
    navigate('/app');
  });
  ipcMain.on('desktop-open-data', () => shell.openPath(path.join(app.getPath('userData'), 'local-data')));
  const presenceTimer = setInterval(() => heartbeat().catch(() => {}), 45000);
  setTimeout(() => heartbeat().catch(() => {}), 12000);
  app.on('before-quit', () => clearInterval(presenceTimer));
  createWindow();
});
app.on('before-quit', () => { if (server && !server.killed) server.kill(); });
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
