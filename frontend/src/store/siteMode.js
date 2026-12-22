import { reactive } from 'vue'
import { getSiteMode } from '../api/settings'

// 網站模式：WEB_SIMULATION_ENABLED 關閉時（預設），網站只是帳號／訂閱／下載站，
// 新建專案與模擬改在桌面版執行；既有專案與報告仍可查看與下載。
export const siteMode = reactive({
  loaded: false,
  webSimulationEnabled: false,
})

let pending = null

export const loadSiteMode = () => {
  if (siteMode.loaded) return Promise.resolve(siteMode)
  if (!pending) {
    pending = getSiteMode()
      .then((res) => {
        siteMode.webSimulationEnabled = !!res.data?.web_simulation_enabled
      })
      .catch(() => {
        // 讀不到時以「網站不提供模擬」處理，與後端預設一致
        siteMode.webSimulationEnabled = false
      })
      .finally(() => {
        siteMode.loaded = true
        pending = null
      })
  }
  return pending.then(() => siteMode)
}

// 與後端 license_service.is_subscription_active 一致：desktop 方案為 active/trialing；
// 舊方案 lite/premium/pro 須在 current_period_end 之前。
export const LEGACY_TIERS = ['lite', 'premium', 'pro']

export const hasDesktopEntitlement = (user) => {
  if (typeof user?.desktop_entitled === 'boolean') return user.desktop_entitled
  const sub = user?.subscription
  if (!sub || !['active', 'trialing'].includes(sub.status)) return false
  const end = sub.current_period_end ? new Date(sub.current_period_end) : null
  if (sub.tier_code === 'desktop') return !end || end > new Date()
  if (LEGACY_TIERS.includes(sub.tier_code)) return !!end && end > new Date()
  return false
}
