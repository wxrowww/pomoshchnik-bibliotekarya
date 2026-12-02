const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('desktopWindow', {
  onStatus: callback => ipcRenderer.on('desktop-status', (_event, message) => callback(message)),
  onTheme: callback => ipcRenderer.on('desktop-theme', (_event, theme) => callback(theme)),
  onMode: callback => ipcRenderer.on('desktop-mode', (_event, mode) => callback(mode)),
  onVersions: callback => ipcRenderer.on('desktop-versions', (_event, versions) => callback(versions)),
  onPermissions: callback => ipcRenderer.on('desktop-permissions', (_event, value) => callback(value)),
  getPermissions: () => ipcRenderer.invoke('desktop-get-permissions'),
  setPermissions: value => ipcRenderer.invoke('desktop-set-permissions', value),
  getRole: () => ipcRenderer.invoke('desktop-get-role'),
  setRole: role => ipcRenderer.invoke('desktop-set-role', role),
  checkVersions: () => ipcRenderer.send('desktop-check-versions'),
  downloadUpdate: () => ipcRenderer.send('desktop-download-update'),
  openData: () => ipcRenderer.send('desktop-open-data'),
  navigate: destination => ipcRenderer.send('desktop-navigate', destination),
  mode: selected => ipcRenderer.send('desktop-mode', selected),
  sync: () => ipcRenderer.invoke('desktop-sync'),
  logout: () => ipcRenderer.invoke('desktop-logout'),
  linkSite: () => ipcRenderer.send('desktop-link-site'),
  unlinkSite: () => ipcRenderer.invoke('desktop-unlink-site'),
  siteState: () => ipcRenderer.invoke('desktop-site-state'),
  openSettings: () => ipcRenderer.send('desktop-settings'),
  closeSettings: () => ipcRenderer.send('desktop-settings-close'),
  action: name => {
    if (['minimize', 'maximize', 'close', 'sidebar'].includes(name)) ipcRenderer.send('window-action', name);
  }
});
