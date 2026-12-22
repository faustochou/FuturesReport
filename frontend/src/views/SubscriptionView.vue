<template>
  <main class="sub-page">
    <section class="sub-hero">
      <p class="eyebrow">{{ $t('subscription.plans') }}</p>
      <h1>{{ $t('subscription.heroTitle') }}</h1>
      <p class="sub-desc">{{ $t('subscription.heroDesc') }}</p>
    </section>

    <!-- Checkout result banners -->
    <div v-if="checkoutResult === 'success'" class="banner success-banner">
      {{ $t('subscription.successBanner') }}
    </div>
    <div v-if="checkoutResult === 'cancel'" class="banner cancel-banner">
      {{ $t('subscription.cancelBanner') }}
    </div>

    <!-- Current subscription info (if logged in and subscribed) -->
    <section v-if="currentSub" class="current-sub-card">
      <div>
        <p class="eyebrow">{{ $t('subscription.currentPlan') }}</p>
        <p class="current-tier">{{ activeTier?.display_name ?? currentSub.tier_code }}</p>
        <p class="current-status">
          {{ $t('subscription.statusLabel') }}：<strong>{{ statusLabel(currentSub.status) }}</strong>
          <span v-if="currentSub.current_period_end">
            · {{ $t('subscription.expiryLabel') }} {{ formatDate(currentSub.current_period_end) }}
          </span>
        </p>
      </div>
      <button class="outline-btn" type="button" :disabled="portalLoading" @click="goPortal">
        {{ portalLoading ? $t('subscription.redirecting') : $t('subscription.manageBtn') }}
      </button>
    </section>

    <!-- 舊方案（Lite / Premium / Pro）用戶：期內可使用桌面版 -->
    <div v-if="isLegacyPlan" class="banner legacy-banner">
      {{ legacyEntitled
        ? $t('subscription.legacyNotice', { plan: activeTier?.display_name ?? currentSub.tier_code, date: formatDate(currentSub.current_period_end) })
        : $t('subscription.legacyExpired', { plan: activeTier?.display_name ?? currentSub.tier_code }) }}
    </div>

    <!-- Single desktop plan -->
    <section class="pricing-grid single-plan">
      <article
        class="pricing-card"
        :class="{
          'featured-card': planOpen,
          'disabled-card': !planOpen,
          'current-card': isCurrentDesktop,
        }"
      >
        <div class="plan-header">
          <p class="eyebrow" :class="{ 'coming-soon-tag': !planOpen }">
            {{ planOpen ? $t('subscription.desktopTag') : $t('subscription.comingSoon') }}
          </p>
          <h2>{{ $t('subscription.desktopName') }}</h2>
          <p v-if="priceText" class="plan-price" :class="{ 'plan-price--dim': !planOpen }">
            {{ priceText }} <span class="period">{{ periodText }}</span>
          </p>
          <p v-else class="plan-price plan-price--dim">{{ $t('subscription.priceAtCheckout') }}</p>
        </div>

        <ul class="plan-features" :class="{ 'dim-features': !planOpen }">
          <li>✓ {{ $t('subscription.desktopF1') }}</li>
          <li>✓ {{ $t('subscription.desktopF2') }}</li>
          <li>✓ {{ $t('subscription.desktopF3') }}</li>
          <li>✓ {{ $t('subscription.desktopF4', { n: maxDevices }) }}</li>
          <li>✓ {{ $t('subscription.desktopF5', { days: offlineDays }) }}</li>
          <li>✓ {{ $t('subscription.desktopF6') }}</li>
        </ul>

        <template v-if="planOpen">
          <button
            class="primary-btn"
            type="button"
            :disabled="!isLoggedIn || !!checkoutLoading || isCurrentDesktop"
            @click="choosePlan"
          >
            <span v-if="checkoutLoading">{{ $t('subscription.redirecting') }}</span>
            <span v-else-if="!isLoggedIn">{{ $t('subscription.loginFirst') }}</span>
            <span v-else-if="isCurrentDesktop">{{ $t('subscription.currentPlanBtn') }}</span>
            <span v-else-if="viaPortal">{{ $t('subscription.switchPlanBtn') }}</span>
            <span v-else>{{ $t('subscription.subscribeBtn') }}</span>
          </button>
          <p v-if="!isLoggedIn" class="login-hint">
            <button class="text-link" type="button" @click="router.push('/')">{{ $t('subscription.loginHint') }}</button>
            {{ $t('subscription.loginHintPost') }}
          </p>
        </template>
        <button v-else class="disabled-btn" type="button" disabled>{{ $t('subscription.comingSoon') }}</button>

        <button class="text-link download-link" type="button" @click="router.push('/download')">
          {{ $t('subscription.goDownload') }}
        </button>
      </article>
    </section>
    <p v-if="subError" class="error-text plan-error">{{ subError }}</p>
  </main>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { authState } from '../store/auth'
import { hasDesktopEntitlement, LEGACY_TIERS } from '../store/siteMode'
import {
  getPublicTiers,
  getSubscriptionStatus,
  createCheckoutSession,
  createPortalSession,
} from '../api/subscription'
import { getDownloadInfo } from '../api/license'

const router = useRouter()
const route  = useRoute()
const { t, locale } = useI18n()

// 網站只販售單一的桌面版方案（desktop）。Lite / Premium / Pro 已停止新購，
// 既有訂閱照常續到期，期內可使用桌面版。
const DESKTOP = 'desktop'

const desktopTier = ref(null)            // { is_available, price } from GET /api/subscription/tiers
const planOpen    = computed(() => !!desktopTier.value?.is_available)
const maxDevices  = ref(2)
const offlineDays = ref(7)

const isLoggedIn      = computed(() => !!authState.token)
const checkoutLoading = ref(false)
const portalLoading   = ref(false)
const subError        = ref('')
const currentSub      = ref(null)
const activeTier      = ref(null)
const checkoutResult  = computed(() => route.query.checkout || '')

const hasLiveSub = computed(() =>
  !!currentSub.value && ['active', 'trialing'].includes(currentSub.value.status)
)
const isCurrentDesktop = computed(() => hasLiveSub.value && currentSub.value.tier_code === DESKTOP)
const isLegacyPlan = computed(() => hasLiveSub.value && LEGACY_TIERS.includes(currentSub.value.tier_code))
const legacyEntitled = computed(() => isLegacyPlan.value && hasDesktopEntitlement({ subscription: currentSub.value }))
// A Stripe-billed subscriber changes plan in the billing portal (a second checkout
// would bill them twice); admin-granted plans have no Stripe subscription.
const viaPortal = computed(() => hasLiveSub.value && !!currentSub.value.stripe_subscription_id)

const priceText = computed(() => {
  const price = desktopTier.value?.price
  if (!price) return ''
  const lang = locale.value === 'en' ? 'en-US' : locale.value === 'zh' ? 'zh-CN' : 'zh-TW'
  try {
    return new Intl.NumberFormat(lang, { style: 'currency', currency: price.currency }).format(price.amount)
  } catch {
    return `${price.currency} ${price.amount}`
  }
})
const periodText = computed(() =>
  desktopTier.value?.price?.interval === 'year' ? t('subscription.perYear') : t('subscription.perMonth')
)

const loadTiers = async () => {
  try {
    const res = await getPublicTiers()
    desktopTier.value = (res.data?.tiers || []).find(tier => tier.tier_code === DESKTOP) || null
  } catch {
    desktopTier.value = null
  }
}

const loadLicenseInfo = async () => {
  try {
    const res = await getDownloadInfo()
    maxDevices.value  = res.data?.max_devices || 2
    offlineDays.value = res.data?.offline_days || 7
  } catch {
    // keep defaults
  }
}

const loadStatus = async () => {
  if (!isLoggedIn.value) return
  try {
    const res = await getSubscriptionStatus()
    currentSub.value  = res.data?.subscription  || null
    activeTier.value  = res.data?.active_tier    || null
  } catch {
    // Not subscribed yet — that's fine
  }
}

const choosePlan = () => (viaPortal.value ? goPortal() : subscribe())

const subscribe = async () => {
  if (!isLoggedIn.value) return
  subError.value        = ''
  checkoutLoading.value = true
  try {
    const res = await createCheckoutSession(DESKTOP)
    const url = res.data?.checkout_url
    if (url) window.location.href = url
  } catch (err) {
    subError.value = err.message || t('subscription.checkoutError')
  } finally {
    checkoutLoading.value = false
  }
}

const goPortal = async () => {
  subError.value      = ''
  portalLoading.value = true
  try {
    const res = await createPortalSession()
    const url = res.data?.portal_url
    if (url) window.location.href = url
  } catch (err) {
    subError.value = err.message || t('subscription.portalError')
  } finally {
    portalLoading.value = false
  }
}

const statusLabel = (s) => ({
  active:              t('subscription.statusActive'),
  trialing:            t('subscription.statusTrialing'),
  canceled:            t('subscription.statusCanceled'),
  past_due:            t('subscription.statusPastDue'),
  incomplete:          t('subscription.statusIncomplete'),
  incomplete_expired:  t('subscription.statusExpired'),
  unpaid:              t('subscription.statusUnpaid'),
}[s] || s)

const formatDate = (iso) => {
  if (!iso) return ''
  const lang = locale.value === 'en' ? 'en-US' : locale.value === 'zh' ? 'zh-CN' : 'zh-TW'
  return new Date(iso).toLocaleDateString(lang, { year: 'numeric', month: 'long', day: 'numeric' })
}

onMounted(async () => {
  loadTiers()
  loadLicenseInfo()
  await loadStatus()
})
</script>

<style scoped>
.sub-page {
  min-height: 100vh;
  padding: 0 0 60px;
  background: #f6f6f1;
  color: #111;
  font-family: 'JetBrains Mono', 'Noto Sans TC', monospace;
}

.sub-hero {
  text-align: center;
  padding: 48px 32px 32px;
}

.sub-hero h1 {
  margin: 8px 0 12px;
  font-size: clamp(28px, 5vw, 48px);
  font-weight: 800;
  letter-spacing: -0.02em;
}

.sub-desc {
  margin: 0;
  color: #555;
  font-size: 15px;
}

.eyebrow {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 800;
  text-transform: uppercase;
  color: #666;
  letter-spacing: 0.08em;
}

/* Banners */
.banner {
  max-width: 680px;
  margin: 0 auto 24px;
  padding: 14px 20px;
  border: 1px solid #111;
  font-weight: 800;
  font-size: 14px;
}

.success-banner { background: #f1faf6; border-color: #1a936f; color: #116249; }
.cancel-banner  { background: #fdf6ec; border-color: #c97c2e; color: #7a4a10; }
.legacy-banner  { background: #f3f6fb; border-color: #3b5b8c; color: #23395d; font-weight: 600; line-height: 1.6; }

.pricing-grid.single-plan { max-width: 520px; grid-template-columns: 1fr; }
.download-link { align-self: center; font-size: 13px; }

/* Current subscription */
.current-sub-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  max-width: 680px;
  margin: 0 auto 32px;
  padding: 18px 20px;
  border: 1px solid #111;
  background: #fff;
  box-shadow: 4px 4px 0 #111;
}

.current-tier {
  margin: 4px 0 6px;
  font-size: 22px;
  font-weight: 800;
}

.current-status {
  margin: 0;
  font-size: 13px;
  color: #555;
}

/* Pricing grid */
.pricing-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 18px;
  max-width: 1020px;
  margin: 0 auto;
  padding: 0 32px;
}

.pricing-card {
  border: 1px solid #111;
  background: #fff;
  padding: 28px 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.featured-card {
  box-shadow: 6px 6px 0 #111;
  border-width: 2px;
}

.current-card { border-width: 2px; }

.disabled-card {
  opacity: 0.65;
}

.plan-header { display: grid; gap: 6px; }

.plan-header h2 {
  margin: 0;
  font-size: 28px;
  font-weight: 800;
}

.plan-price {
  margin: 0;
  font-size: 26px;
  font-weight: 800;
}

.plan-price--dim { color: #888; }

.period {
  font-size: 14px;
  font-weight: 400;
  color: #666;
}

.plan-features {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
  font-size: 13px;
  flex: 1;
  align-content: start;
}

.dim-features { color: #888; }

.primary-btn {
  min-height: 44px;
  border: 2px solid #111;
  background: #111;
  color: #fff;
  font: inherit;
  font-size: 14px;
  font-weight: 800;
  cursor: pointer;
}

.primary-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.outline-btn {
  min-height: 38px;
  padding: 0 16px;
  border: 1px solid #111;
  background: #fff;
  color: #111;
  font: inherit;
  font-size: 13px;
  font-weight: 800;
  cursor: pointer;
  flex: none;
}

.outline-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.disabled-btn {
  min-height: 44px;
  border: 1px solid #bbb;
  background: #eee;
  color: #999;
  font: inherit;
  font-size: 14px;
  font-weight: 800;
  cursor: not-allowed;
}

.coming-soon-tag { color: #c97c2e; }

.login-hint {
  margin: 0;
  font-size: 12px;
  color: #666;
  text-align: center;
}

.text-link {
  background: none;
  border: none;
  color: #111;
  font: inherit;
  font-weight: 800;
  cursor: pointer;
  text-decoration: underline;
  padding: 0;
}

.error-text { color: #d64545; font-size: 13px; font-weight: 800; margin: 0; }

.plan-error { text-align: center; margin: 16px 32px 0; }

@media (max-width: 640px) {
  .sub-hero    { padding: 32px 16px 24px; }
  .pricing-grid { padding: 0 16px; }
  .plan-error { margin: 16px 16px 0; }
  .current-sub-card { flex-direction: column; align-items: flex-start; }
}
</style>
