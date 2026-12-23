'use strict'
/**
 * FuturesReport desktop shell (Windows + macOS).
 *
 * Starts Neo4j -> Ollama -> backend (see services.js), shows a splash window while they
 * come up, then loads the backend-served frontend in the main window. Every child is
 * killed when the app quits. Command line:
 *   --quit   ask an already running instance to quit (used by scripts / the installer)
 */
const fs = require('node:fs')
const path = require('node:path')
const { app, BrowserWindow, Menu, Tray, dialog, ipcMain, nativeImage, shell } = require('electron')
const { IS_MAC, IS_WIN, dataDir, runtime, ensureDir } = require('./paths')
const { PidRegistry } = require('./processes')
const { Services, SETTINGS_FILE } = require('./services')
const { strings } = require('./i18n')

const SOURCE_URL = 'https://github.com/faustochou/FuturesReport'
const UPDATE_URL = 'https://report.nexorasocial.net/downloads/desktop/'

const DATA_DIR = ensureDir(dataDir())
const LOGS_DIR = ensureDir(path.join(DATA_DIR, 'logs'))
// Keep Electron's own cache/profile next to the rest of the app's data.
app.setPath('userData', ensureDir(path.join(DATA_DIR, 'electron')))
app.setAppUserModelId('net.nexorasocial.futuresreport')

const mainLog = path.join(LOGS_DIR, 'desktop.log')
function log(msg) {
  const line = `${new Date().toISOString()} ${msg}\n`
  try { fs.appendFileSync(mainLog, line) } catch {}
  if (!app.isPackaged) process.stdout.write(line)
}

let t = strings('en')
let splash = null
let mainWin = null
let tray = null
let services = null
let quitting = false
let ready = false
let settingsTimer = null
const startedAt = Date.now()

// ------------------------------------------------------------------ single instance

if (!app.requestSingleInstanceLock({ quit: process.argv.includes('--quit') })) {
  app.exit(0)
} else {
  app.on('second-instance', (_e, argv, _cwd, data) => {
    if ((data && data.quit) || argv.includes('--quit')) {
      log('quit requested by a second instance')
      app.quit()
      return
    }
    showMain()
  })
  if (process.argv.includes('--quit')) {
    // Nothing was running: there is nothing to quit.
    app.exit(0)
  }
}

// ------------------------------------------------------------------ windows

const ICON = path.join(__dirname, '..', 'assets', 'icon.png')

function createSplash() {
  splash = new BrowserWindow({
    width: 460,
    height: 300,
    frame: false,
    resizable: false,
    show: false,
    center: true,
    icon: ICON,
    backgroundColor: '#0f172a',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true },
  })
  splash.loadFile(path.join(__dirname, 'splash.html'), { query: { lang: t.lang } })
  splash.once('ready-to-show', () => splash && splash.show())
  splash.on('closed', () => { splash = null })
}

function progress(step, total, text) {
  log(`startup ${step}/${total}: ${text}`)
  if (splash && !splash.isDestroyed()) splash.webContents.send('progress', { step, total, text })
}

function isBackendUrl(url) {
  try {
    return services && new URL(url).origin === services.backendUrl
  } catch {
    return false
  }
}

function openExternalSafe(url) {
  try {
    const { protocol } = new URL(url)
    if (protocol === 'http:' || protocol === 'https:' || protocol === 'mailto:') shell.openExternal(url)
  } catch {}
}

function createMain(url) {
  mainWin = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 960,
    minHeight: 640,
    show: false,
    icon: ICON,
    title: 'FuturesReport',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      spellcheck: false,
    },
  })
  mainWin.webContents.setWindowOpenHandler(({ url: target }) => {
    if (!isBackendUrl(target)) openExternalSafe(target)
    else mainWin.loadURL(target)
    return { action: 'deny' }
  })
  mainWin.webContents.on('will-navigate', (event, target) => {
    if (!isBackendUrl(target)) {
      event.preventDefault()
      openExternalSafe(target)
    }
  })
  mainWin.on('close', (event) => {
    if (!quitting) {
      // Closing the window keeps the local services warm; quit from the tray / menu.
      event.preventDefault()
      mainWin.hide()
      if (IS_WIN && tray && !app._trayHintShown) {
        app._trayHintShown = true
        tray.displayBalloon({ title: 'FuturesReport', content: t.trayHint, iconType: 'info' })
      }
    }
  })
  mainWin.once('ready-to-show', () => {
    mainWin.show()
    if (splash) splash.close()
    log(`main window shown ${((Date.now() - startedAt) / 1000).toFixed(1)} s after launch`)
  })
  mainWin.loadURL(url)
}

function showMain() {
  if (mainWin) {
    if (mainWin.isMinimized()) mainWin.restore()
    mainWin.show()
    mainWin.focus()
  } else if (splash) {
    splash.focus()
  }
}

function showError(title, detail, logName) {
  log(`error: ${title}: ${detail}`)
  const tail = logName && services ? services.logTail(logName) : ''
  const payload = { lang: t.lang, title, detail, log: tail, logsDir: LOGS_DIR }
  const win = new BrowserWindow({
    width: 760,
    height: 560,
    icon: ICON,
    title: `FuturesReport — ${t.errorTitle}`,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true },
  })
  win.setMenuBarVisibility(false)
  // Without a working main window there is nothing to stay in the tray for.
  win.on('closed', () => { if (!ready) app.quit() })
  win.loadFile(path.join(__dirname, 'error.html'), { query: { data: JSON.stringify(payload) } })
  if (splash) splash.close()
  if (mainWin) mainWin.hide()
}

// ------------------------------------------------------------------ menus & tray

function buildAppMenu() {
  const template = [
    ...(IS_MAC ? [{ role: 'appMenu' }] : []),
    {
      label: t.menuFile,
      submenu: [
        { label: t.openDataFolder, click: () => shell.openPath(DATA_DIR) },
        { label: t.openLogs, click: () => shell.openPath(LOGS_DIR) },
        { type: 'separator' },
        IS_MAC ? { role: 'close' } : { label: t.quit, accelerator: 'Ctrl+Q', click: () => app.quit() },
      ],
    },
    { role: 'editMenu', label: t.menuEdit },
    {
      label: t.menuView,
      submenu: [{ role: 'reload' }, { role: 'forceReload' }, { role: 'toggleDevTools' }, { type: 'separator' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }],
    },
    { role: 'windowMenu', label: t.menuWindow },
    {
      role: 'help',
      label: t.menuHelp,
      submenu: [
        { label: t.checkUpdates, click: () => checkForUpdates(true) },
        { label: t.sourceCode, click: () => shell.openExternal(SOURCE_URL) },
        { label: t.about, click: showAbout },
      ],
    },
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

function buildTray() {
  const img = nativeImage.createFromPath(path.join(__dirname, '..', 'assets',
    IS_MAC ? 'trayTemplate.png' : 'tray.png'))
  if (IS_MAC) img.setTemplateImage(true)
  tray = new Tray(img)
  tray.setToolTip('FuturesReport')
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: t.open, click: showMain },
    { label: t.openDataFolder, click: () => shell.openPath(DATA_DIR) },
    { label: t.openLogs, click: () => shell.openPath(LOGS_DIR) },
    { type: 'separator' },
    { label: t.checkUpdates, click: () => checkForUpdates(true) },
    { label: t.sourceCode, click: () => shell.openExternal(SOURCE_URL) },
    { label: t.about, click: showAbout },
    { type: 'separator' },
    { label: t.quit, click: () => app.quit() },
  ]))
  tray.on('click', showMain)
}

function runtimeVersions() {
  try { return JSON.parse(fs.readFileSync(runtime().versions, 'utf8')) } catch { return {} }
}

function showAbout() {
  const v = runtimeVersions()
  dialog.showMessageBox({
    type: 'info',
    title: t.about,
    message: `FuturesReport ${app.getVersion()}`,
    detail: [
      t.aboutLicense,
      SOURCE_URL,
      '',
      `Electron ${process.versions.electron} · Python ${v.python || '?'} · Ollama ${v.ollama || '?'}`,
      `Neo4j Community ${v.neo4j || '?'} (GPLv3) · Eclipse Temurin ${v.jre || '?'}`,
      '',
      `${t.dataFolder}: ${DATA_DIR}`,
    ].join('\n'),
    buttons: ['OK', t.sourceCode],
  }).then(({ response }) => { if (response === 1) shell.openExternal(SOURCE_URL) })
}

// ------------------------------------------------------------------ updates

let updater = null
function checkForUpdates(manual) {
  if (!app.isPackaged || process.env.FR_DESKTOP_NO_UPDATES === '1') {
    if (manual) dialog.showMessageBox({ message: t.updatesDisabled })
    return
  }
  if (!updater) {
    const { autoUpdater } = require('electron-updater')
    updater = autoUpdater
    updater.autoDownload = false
    updater.logger = { info: log, warn: log, error: log, debug: () => {} }
    updater.setFeedURL({ provider: 'generic', url: UPDATE_URL })
    updater.on('update-available', async (info) => {
      const { response } = await dialog.showMessageBox({
        type: 'info', message: t.updateAvailable(info.version), buttons: [t.download, t.later], defaultId: 0,
      })
      if (response === 0) updater.downloadUpdate()
    })
    updater.on('update-downloaded', async () => {
      const { response } = await dialog.showMessageBox({
        type: 'info', message: t.updateReady, buttons: [t.restartNow, t.later], defaultId: 0,
      })
      if (response === 0) {
        quitting = true
        await shutdown()
        shutdownDone = true
        updater.quitAndInstall()
      }
    })
  }
  updater._manual = manual
  updater.checkForUpdates().then((r) => {
    if (manual && (!r || !r.isUpdateAvailable)) dialog.showMessageBox({ message: t.upToDate })
  }).catch((err) => {
    log(`update check failed: ${err.message}`)
    if (manual) dialog.showMessageBox({ type: 'warning', message: t.updateFailed, detail: err.message })
  })
}

// ------------------------------------------------------------------ startup

function watchSettings() {
  // The setup wizard writes models_dir into desktop_settings.json; Ollama only reads
  // OLLAMA_MODELS at start, so restart it whenever the file changes what Ollama needs.
  const file = path.join(DATA_DIR, SETTINGS_FILE)
  let busy = false
  fs.watchFile(file, { interval: 2000 }, async () => {
    if (busy || quitting || !services) return
    busy = true
    try {
      await services.reloadOllamaIfChanged()
    } catch (err) {
      showError(t.ollamaRestartFailed, err.message, 'ollama')
    } finally {
      busy = false
    }
  })
  settingsTimer = file
}

async function startServices() {
  const rt = runtime()
  const registry = new PidRegistry(DATA_DIR)
  await registry.reapStale(log)
  services = new Services({
    rt,
    dataDir: DATA_DIR,
    logsDir: LOGS_DIR,
    registry,
    log,
    onCrash: (name, code, signal) => {
      if (quitting) return
      if (!ready) return // waitFor() reports startup failures itself
      showError(t.crashed(name), `exit code ${code}${signal ? `, signal ${signal}` : ''}`, name)
    },
  })
  services.checkRuntime()

  progress(1, 3, t.stepNeo4j)
  const neo4jReady = services.startNeo4j().then(() => log(`neo4j ready on bolt ${services.ports.neo4jBolt}`))
  // Ollama starts while the JVM warms up; both must be ready before the backend.
  progress(2, 3, t.stepOllama)
  const ollamaReady = services.startOllama().then(() => log(`ollama ready on ${services.ports.ollama}`))
  try {
    await ollamaReady
  } catch (err) {
    err.child = 'ollama'
    throw err
  }
  try {
    await neo4jReady
  } catch (err) {
    err.child = 'neo4j'
    throw err
  }
  progress(3, 3, t.stepBackend)
  try {
    await services.startBackend()
  } catch (err) {
    err.child = 'backend'
    throw err
  }
  ready = true
  log(`backend ready at ${services.backendUrl} after ${((Date.now() - startedAt) / 1000).toFixed(1)} s`)
}

async function shutdown() {
  if (settingsTimer) fs.unwatchFile(settingsTimer)
  if (services) {
    log('stopping services')
    await services.stopAll()
    log('services stopped')
  }
}

app.whenReady().then(async () => {
  t = strings(app.getLocale())
  buildAppMenu()
  buildTray()
  createSplash()
  ipcMain.handle('fr:pick-folder', async (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    const res = await dialog.showOpenDialog(win, { properties: ['openDirectory', 'createDirectory'] })
    return res.canceled ? null : res.filePaths[0]
  })
  ipcMain.handle('fr:open-logs', () => shell.openPath(LOGS_DIR))
  ipcMain.handle('fr:restart', () => { app.relaunch(); app.quit() })
  ipcMain.handle('fr:quit', () => app.quit())
  ipcMain.handle('fr:info', () => ({ version: app.getVersion(), dataDir: DATA_DIR, sourceUrl: SOURCE_URL }))

  try {
    await startServices()
  } catch (err) {
    showError(t.startFailed, err.message, err.child)
    return
  }
  createMain(services.backendUrl)
  watchSettings()
  setTimeout(() => checkForUpdates(false), 15000)
})

app.on('activate', showMain)
app.on('window-all-closed', () => {
  // Stay alive in the tray; quitting is explicit.
})

let shutdownDone = false
app.on('before-quit', (event) => {
  quitting = true
  if (shutdownDone) return
  event.preventDefault()
  shutdown().catch((err) => log(`shutdown error: ${err.message}`)).finally(() => {
    shutdownDone = true
    app.quit()
  })
})

process.on('uncaughtException', (err) => log(`uncaught: ${err.stack || err}`))
