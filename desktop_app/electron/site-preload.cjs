const {contextBridge, ipcRenderer} = require('electron');
// Мини-мост для страницы «Доступ и устройства»: настройки этого компьютера.
contextBridge.exposeInMainWorld('multitoolDevice', {
  get: () => ipcRenderer.invoke('desktop-get-permissions'),
  set: value => ipcRenderer.invoke('desktop-set-permissions', value || {}),
  remote: (path, method, body) => ipcRenderer.invoke('desktop-remote', {path, method, body}),
  openSettings: () => ipcRenderer.send('desktop-settings'),
  linkSite: () => ipcRenderer.send('desktop-link-site'),
  notify: (title, body) => ipcRenderer.invoke('desktop-notify', {title, body})
});
