import { createRouter, createWebHistory } from 'vue-router'
import Home from '../views/Home.vue'
import Process from '../views/MainView.vue'
import SimulationView from '../views/SimulationView.vue'
import SimulationRunView from '../views/SimulationRunView.vue'
import ReportView from '../views/ReportView.vue'
import InteractionView from '../views/InteractionView.vue'
import AdminView from '../views/AdminView.vue'
import SubscriptionView from '../views/SubscriptionView.vue'
import SimulateLaunchView from '../views/SimulateLaunchView.vue'
import PrivacyPolicyView from '../views/PrivacyPolicyView.vue'
import FreeApplicationView from '../views/FreeApplicationView.vue'
import DownloadView from '../views/DownloadView.vue'
import DesktopActivateView from '../views/desktop/DesktopActivateView.vue'
import SetupWizard from '../views/desktop/SetupWizard.vue'
import { authState } from '../store/auth'
import { hasDesktopEntitlement, loadSiteMode } from '../store/siteMode'
import { desktopState, isDesktop, loadDesktopStatus } from '../store/desktop'

const routes = [
  {
    path: '/',
    name: 'Home',
    component: Home
  },
  {
    path: '/subscription',
    name: 'Subscription',
    component: SubscriptionView
  },
  {
    path: '/download',
    name: 'Download',
    component: DownloadView
  },
  {
    path: '/launch',
    name: 'SimulateLaunch',
    component: SimulateLaunchView,
    meta: { requiresSubscription: true }
  },
  {
    path: '/process/:projectId',
    name: 'Process',
    component: Process,
    props: true
  },
  {
    path: '/simulation/:simulationId',
    name: 'Simulation',
    component: SimulationView,
    props: true
  },
  {
    path: '/simulation/:simulationId/start',
    name: 'SimulationRun',
    component: SimulationRunView,
    props: true
  },
  {
    path: '/report/:reportId',
    name: 'Report',
    component: ReportView,
    props: true
  },
  {
    path: '/interaction/:reportId',
    name: 'Interaction',
    component: InteractionView,
    props: true
  },
  {
    path: '/admin',
    name: 'Admin',
    component: AdminView
  },
  {
    path: '/privacy-policy',
    name: 'PrivacyPolicy',
    component: PrivacyPolicyView
  },
  {
    path: '/free-application',
    name: 'FreeApplication',
    component: FreeApplicationView
  },
  // 桌面版專用（網站版建置時不會被導向這些路由）
  {
    path: '/desktop/activate',
    name: 'DesktopActivate',
    component: DesktopActivateView
  },
  {
    path: '/desktop/setup',
    name: 'DesktopSetup',
    component: SetupWizard,
    props: { firstRun: true }
  },
  {
    path: '/desktop/models',
    name: 'DesktopModels',
    component: SetupWizard
  }
]

// 桌面版沒有的網站頁面：一律回到工作區
const DESKTOP_HIDDEN_ROUTES = ['Home', 'Subscription', 'Download', 'Admin', 'FreeApplication']
const DESKTOP_ROUTES = ['DesktopActivate', 'DesktopSetup', 'DesktopModels']

const desktopGuard = async (to) => {
  await loadDesktopStatus()
  if (DESKTOP_HIDDEN_ROUTES.includes(to.name)) return { path: '/launch' }
  if (to.name === 'DesktopActivate') return true
  if (!desktopState.loaded) return { name: 'DesktopActivate' }  // 後端還沒回應

  const active = desktopState.license?.state === 'active'
  if (!active) {
    // 授權失效：只能啟用，或使用者選擇先唯讀瀏覽既有專案
    if (desktopState.readonlyBrowse && !DESKTOP_ROUTES.includes(to.name)) return true
    return { name: 'DesktopActivate' }
  }
  if (!desktopState.setupComplete && !DESKTOP_ROUTES.includes(to.name)) {
    return { name: 'DesktopSetup' }
  }
  if (desktopState.setupComplete && to.name === 'DesktopSetup') return { name: 'DesktopModels' }
  return true
}

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach(async (to, _from, next) => {
  if (isDesktop) {
    const result = await desktopGuard(to)
    if (result !== true) {
      next(result)
      return
    }
    if (DESKTOP_ROUTES.includes(to.name)) {
      next()
      return
    }
  }

  // Block non-admin users from /admin
  if (to.name === 'Admin') {
    const isAdmin = authState.user?.is_admin
    const hasAdminToken = !!localStorage.getItem('futures_admin_token')
    if (!isAdmin && !hasAdminToken) {
      next({ path: '/' })
      return
    }
  }

  // Pages with requiresSubscription: redirect to /subscription when not subscribed.
  // The SimulateLaunchView also shows its own gate UI for finer-grained feedback,
  // but this guard prevents direct URL access without any subscription at all.
  if (to.meta?.requiresSubscription) {
    if (!authState.token) {
      next({ path: '/' })
      return
    }
    // 網站不再提供模擬時，/launch 只剩既有專案清單（唯讀），登入即可查看
    const mode = await loadSiteMode()
    if (mode.webSimulationEnabled && !hasDesktopEntitlement(authState.user)) {
      next({ path: '/subscription' })
      return
    }
  }

  next()
})

export default router
