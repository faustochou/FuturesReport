import service from './index'

// 桌面版（APP_MODE=desktop）專用：只有桌面版後端才有 /api/desktop
export const getDesktopStatus = () => service.get('/api/desktop/status')
export const activateLicense = (username, password) =>
  service.post('/api/desktop/license/activate', { username, password })
export const refreshLicense = () => service.post('/api/desktop/license/refresh')
export const deactivateLicense = () => service.post('/api/desktop/license/deactivate')

export const getLocalModels = (refresh = false) =>
  service.get('/api/desktop/models', { params: refresh ? { refresh: 1 } : {} })
export const pullLocalModel = (tag) => service.post('/api/desktop/models/pull', { tag })
export const getPullProgress = () => service.get('/api/desktop/models/pull')
export const selectLocalModel = (tag) => service.post('/api/desktop/models/select', { tag })
export const deleteLocalModel = (tag) => service.delete(`/api/desktop/models/${encodeURIComponent(tag)}`)
export const setModelsDir = (modelsDir) => service.put('/api/desktop/settings', { models_dir: modelsDir })
