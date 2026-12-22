import service from './index'

// Public: installer version / URL / source-code links for the download page
export const getDownloadInfo = () => service.get('/api/license/download')

// Public: model manifest the desktop app downloads from
export const getModelsManifest = () => service.get('/api/license/models')

// Logged-in user: licence status and activated devices
export const getMyLicense = () => service.get('/api/license/me')

export const deactivateMyDevice = (id) =>
  service.post(`/api/license/me/devices/${id}/deactivate`)
