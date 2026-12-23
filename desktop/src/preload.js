'use strict'
/**
 * The only bridge between pages and the shell. Exposed as window.futuresDesktop in
 * every window (the app's frontend can use pickFolder() for the models folder).
 */
const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('futuresDesktop', {
  isDesktopShell: true,
  platform: process.platform,
  info: () => ipcRenderer.invoke('fr:info'),
  pickFolder: () => ipcRenderer.invoke('fr:pick-folder'),
  openLogs: () => ipcRenderer.invoke('fr:open-logs'),
  restart: () => ipcRenderer.invoke('fr:restart'),
  quit: () => ipcRenderer.invoke('fr:quit'),
  onProgress: (cb) => ipcRenderer.on('progress', (_e, data) => cb(data)),
})
