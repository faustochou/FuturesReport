<template>
  <main class="dk-page">
    <section class="dk-hero">
      <p class="dk-eyebrow">{{ $t('desktop.activateEyebrow') }}</p>
      <h1>{{ isActive ? $t('desktop.licenceTitle') : $t('desktop.activateTitle') }}</h1>
      <p class="dk-desc">{{ isActive ? $t('desktop.licenceDesc') : $t('desktop.activateDesc') }}</p>
    </section>

    <p v-if="desktopState.error && !desktopState.loaded" class="dk-card dk-alert">
      {{ $t('desktop.backendDown') }}
      <button class="dk-outline-btn" type="button" @click="reload">{{ $t('desktop.retry') }}</button>
    </p>

    <!-- 目前狀態 -->
    <section v-if="lic && lic.state !== 'unactivated'" class="dk-card" :class="{ 'dk-card--main': !isActive }">
      <div class="dk-row">
        <span class="dk-pill" :class="isActive ? 'dk-pill--ok' : 'dk-pill--warn'">
          {{ $t(`desktop.state.${lic.state}`) }}
        </span>
        <span v-if="lic.username" class="dk-muted">{{ $t('desktop.account', { name: lic.username }) }}</span>
      </div>
      <p v-if="stateMessage" class="dk-text">{{ stateMessage }}</p>
      <dl class="dk-meta">
        <div v-if="lic.expires_at"><dt>{{ $t('desktop.expiresAt') }}</dt><dd>{{ fmt(lic.expires_at) }}</dd></div>
        <div v-if="lic.last_refresh_at"><dt>{{ $t('desktop.lastRefresh') }}</dt><dd>{{ fmt(lic.last_refresh_at) }}</dd></div>
        <div v-if="lic.sub_period_end"><dt>{{ $t('desktop.periodEnd') }}</dt><dd>{{ fmt(lic.sub_period_end) }}</dd></div>
      </dl>
      <p v-if="lic.last_error && !isActive" class="dk-error">{{ lic.last_error.message }}</p>
      <div class="dk-actions">
        <button v-if="hasToken" class="dk-primary-btn" type="button" :disabled="busy" @click="doRefresh">
          {{ busy === 'refresh' ? $t('desktop.working') : $t('desktop.refreshBtn') }}
        </button>
        <button v-if="isActive" class="dk-outline-btn" type="button" @click="router.push('/launch')">
          {{ $t('desktop.backToApp') }}
        </button>
        <button v-if="isActive" class="dk-outline-btn" type="button" @click="router.push('/desktop/models')">
          {{ $t('desktop.manageModels') }}
        </button>
      </div>
    </section>

    <!-- 啟用表單 -->
    <section v-if="showForm" class="dk-card dk-card--main">
      <form class="dk-form" @submit.prevent="doActivate">
        <label>
          <span>{{ $t('desktop.username') }}</span>
          <input v-model.trim="form.username" autocomplete="username" required />
        </label>
        <label>
          <span>{{ $t('desktop.password') }}</span>
          <input v-model="form.password" type="password" autocomplete="current-password" required />
        </label>
        <p v-if="formError" class="dk-error">{{ formError }}</p>
        <button class="dk-primary-btn" type="submit" :disabled="busy || lic?.state === 'misconfigured'">
          {{ busy === 'activate' ? $t('desktop.working') : $t('desktop.activateBtn') }}
        </button>
      </form>
      <p class="dk-muted">
        {{ $t('desktop.noAccount') }}
        <a class="dk-link" :href="websiteUrl('/subscription')" target="_blank" rel="noopener">{{ $t('desktop.goWebsite') }}</a>
      </p>
    </section>

    <!-- 其他動作 -->
    <section class="dk-card dk-card--plain">
      <div class="dk-actions">
        <button v-if="!isActive" class="dk-text-btn" type="button" @click="browseReadonly">
          {{ $t('desktop.browseReadonly') }}
        </button>
        <a class="dk-text-btn" :href="websiteUrl('/subscription')" target="_blank" rel="noopener">{{ $t('desktop.manageOnWebsite') }}</a>
        <button v-if="hasToken" class="dk-text-btn dk-danger" type="button" :disabled="busy" @click="doDeactivate">
          {{ $t('desktop.deactivateBtn') }}
        </button>
      </div>
      <p class="dk-muted dk-small">{{ $t('desktop.offlineNote') }}</p>
    </section>
  </main>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  activate,
  deactivate,
  desktopState,
  loadDesktopStatus,
  refresh,
  setReadonlyBrowse
} from '../../store/desktop'
import './desktop.css'

const router = useRouter()
const { t, locale } = useI18n()

const form = reactive({ username: '', password: '' })
const formError = ref('')
const busy = ref('')

const lic = computed(() => desktopState.license)
const isActive = computed(() => lic.value?.state === 'active')
// 有 token 的狀態：可以直接「重新驗證」，不必再輸入密碼
const hasToken = computed(() => ['active', 'expired', 'clock_error'].includes(lic.value?.state))
const showForm = computed(() => !hasToken.value)

const stateMessage = computed(() => {
  const st = lic.value?.state
  if (!st || st === 'active' || st === 'unactivated') return ''
  if (st === 'revoked') {
    const reason = lic.value.reason
    const key = `desktop.reason.${reason}`
    return t('desktop.stateMsg.revoked', { reason: reason ? t(key) : '—' })
  }
  return t(`desktop.stateMsg.${st}`)
})

const fmt = (iso) => {
  try {
    return new Date(iso).toLocaleString(locale.value)
  } catch {
    return iso
  }
}

const websiteUrl = (path) => (lic.value?.server_url || 'https://report.nexorasocial.net') + path

const afterActive = () => {
  router.push(desktopState.setupComplete ? '/launch' : '/desktop/setup')
}

const doActivate = async () => {
  formError.value = ''
  busy.value = 'activate'
  try {
    await activate(form.username, form.password)
    form.password = ''
    afterActive()
  } catch (err) {
    formError.value = err.isNetworkError ? t('desktop.backendDown') : err.message
  } finally {
    busy.value = ''
  }
}

const doRefresh = async () => {
  busy.value = 'refresh'
  try {
    await refresh()
  } catch {
    // 錯誤訊息會出現在 lic.last_error
  } finally {
    busy.value = ''
  }
  if (isActive.value) afterActive()
}

const doDeactivate = async () => {
  if (!window.confirm(t('desktop.deactivateConfirm'))) return
  busy.value = 'deactivate'
  try {
    await deactivate()
  } catch (err) {
    window.alert(err.message)
  } finally {
    busy.value = ''
  }
}

const browseReadonly = () => {
  setReadonlyBrowse(true)
  router.push('/launch')
}

const reload = () => loadDesktopStatus(true)

loadDesktopStatus(true)
</script>
