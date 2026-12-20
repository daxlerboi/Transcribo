const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  platform: process.platform,
  isElectron: true,
  notify: (title, body) => ipcRenderer.send('transcribo:notify', {
    title: String(title || 'Transcribo').slice(0, 120),
    body: String(body || '').slice(0, 500),
  }),
  onOpenFile: (callback) => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, file) => callback(file);
    ipcRenderer.on('transcribo:open-file', listener);
    return () => ipcRenderer.removeListener('transcribo:open-file', listener);
  },
});
