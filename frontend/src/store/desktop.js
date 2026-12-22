import { reactive } from 'vue'
import {
  activateLicense,
  deactivateLicense,
  getDesktopStatus,
  refreshLicense
} from '../api/desktop'
import { adoptSession } from './auth'

export { isDesktop } from '../config/appMode'

const READONLY_KEY = 'futures_desktop_readonly'
const STATUS_POLL_MS = 10 * 60 * 1000

export const desktopState = reactive({
  loaded: false,
  error: '',
  license: null,
  settings: null,
  ollama: null,
  setupComplete: false,
  // 授權失效時使用者可選擇先唯讀瀏覽既有專案（只限這次開啟）
  readonlyBrowse: sessionStorage.getItem(READONLY_KEY) === '1'
})

let pending = null
let poller = null

const apply = (data) => {
  desktopState.license = data.license
  desktopState.settings = data.settings
  desktopState.ollama = data.ollama
  desktopState.setupComplete = !!data.setup_complete
  desktopState.loaded = true
  desktopState.error = ''
  adoptSession(data.token, data.user)
}

export const loadDesktopStatus = (force = false) => {
  if (desktopState.loaded && !force) return Promise.resolve(desktopState)
  if (!pending) {
    pending = getDesktopStatus()
      .then((res) => apply(res.data))
      .catch((err) => {
        desktopState.error = err.message || 'BACKEND_UNREACHABLE'
      })
      .finally(() => {
        pending = null
      })
  }
  if (!poller) {
    // 授權可能在使用中到期（或背景更新成功），定期重新讀取
    poller = setInterval(() => loadDesktopStatus(true), STATUS_POLL_MS)
  }
  return pending.then(() => desktopState)
}

export const licenseActive = () => desktopState.license?.state === 'active'

export const activate = async (username, password) => {
  await activateLicense(username, password)
  setReadonlyBrowse(false)
  return loadDesktopStatus(true)
}

export const refresh = async () => {
  try {
    await refreshLicense()
  } finally {
    await loadDesktopStatus(true)
  }
  return desktopState
}

export const deactivate = async () => {
  await deactivateLicense()
  return loadDesktopStatus(true)
}

export const setReadonlyBrowse = (on) => {
  desktopState.readonlyBrowse = !!on
  if (on) sessionStorage.setItem(READONLY_KEY, '1')
  else sessionStorage.removeItem(READONLY_KEY)
}
