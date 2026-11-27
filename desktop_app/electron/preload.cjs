const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('desktopWindow', {
  onStatus: callback => ipcRenderer.on('desktop-status', (_event, message) => callback(message)),
  onTheme: callback => ipcRenderer.on('desktop-theme', (_event, theme) => callback(theme)),
  onMode: callback => ipcRenderer.on('desktop-mode', (_event, mode) => callback(mode)),
  onVersions: callback => ipcRenderer.on('desktop-versions', (_event, versions) => callback(versions)),
  getPermissions: () => ipcRenderer.invoke('desktop-get-permissions'),
  setPermissions: value => ipcRenderer.invoke('desktop-set-permissions', value),
  checkVersions: () => ipcRenderer.send('desktop-check-versions'),
  downloadUpdate: () => ipcRenderer.send('desktop-download-update'),
  openData: () => ipcRenderer.send('desktop-open-data'),
  navigate: destination => ipcRenderer.send('desktop-navigate', destination),
  mode: selected => ipcRenderer.send('desktop-mode', selected),
  sync: () => ipcRenderer.send('desktop-sync'),
  openSettings: () => ipcRenderer.send('desktop-settings'),
  closeSettings: () => ipcRenderer.send('desktop-settings-close'),
  action: name => {
    if (['minimize', 'maximize', 'close'].includes(name)) ipcRenderer.send('window-action', name);
  }
});
