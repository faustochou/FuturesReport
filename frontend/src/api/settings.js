import service from './index'

// Public settings – no auth required
export const getSocialLinks = () => service.get('/api/settings/social')

// Whether the website still runs simulations (otherwise: download the desktop app)
export const getSiteMode = () => service.get('/api/settings/site-mode')
