'use strict'
/**
 * Where things live.
 *
 * Read-only runtime (shipped with the app): process.resourcesPath when packaged,
 * desktop/build/stage when running `npm start` from a checkout after bundle-runtime.
 *
 * Writable data (kept across updates and, unless the user says otherwise, uninstalls):
 *   Windows  %LOCALAPPDATA%\FuturesReport
 *   macOS    ~/Library/Application Support/FuturesReport
 * FR_DESKTOP_DATA_DIR overrides it (tests, portable setups).
 */
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { app } = require('electron')

const IS_WIN = process.platform === 'win32'
const IS_MAC = process.platform === 'darwin'

function resourcesDir() {
  if (process.env.FR_DESKTOP_RESOURCES_DIR) return path.resolve(process.env.FR_DESKTOP_RESOURCES_DIR)
  return app.isPackaged ? process.resourcesPath : path.join(__dirname, '..', 'build', 'stage')
}

function dataDir() {
  if (process.env.FR_DESKTOP_DATA_DIR) return path.resolve(process.env.FR_DESKTOP_DATA_DIR)
  if (IS_WIN) {
    const local = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
    return path.join(local, 'FuturesReport')
  }
  if (IS_MAC) return path.join(os.homedir(), 'Library', 'Application Support', 'FuturesReport')
  return path.join(process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share'), 'FuturesReport')
}

function runtime() {
  const res = resourcesDir()
  return {
    resources: res,
    python: IS_WIN ? path.join(res, 'python', 'python.exe') : path.join(res, 'python', 'bin', 'python3'),
    pythonDir: path.join(res, 'python'),
    backendDir: path.join(res, 'backend'),
    frontendDist: path.join(res, 'frontend', 'dist-desktop'),
    ollama: IS_WIN ? path.join(res, 'ollama', 'ollama.exe') : path.join(res, 'ollama', 'ollama'),
    neo4jHome: path.join(res, 'neo4j'),
    java: IS_WIN ? path.join(res, 'jre', 'bin', 'java.exe') : path.join(res, 'jre', 'bin', 'java'),
    javaHome: path.join(res, 'jre'),
    licensePublicKey: path.join(res, 'license-public-key.txt'),
    versions: path.join(res, 'runtime-versions.json'),
  }
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true })
  return dir
}

module.exports = { IS_WIN, IS_MAC, resourcesDir, dataDir, runtime, ensureDir }
