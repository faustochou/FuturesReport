<template>
  <main class="dl-page">
    <section class="dl-hero">
      <p class="eyebrow">{{ $t('download.eyebrow') }}</p>
      <h1>{{ $t('download.heroTitle') }}</h1>
      <p class="dl-desc">{{ $t('download.heroDesc') }}</p>
    </section>

    <!-- Installer -->
    <section class="dl-card dl-main">
      <div class="dl-main-info">
        <p class="eyebrow">{{ $t('download.installerTitle') }}</p>
        <h2>FuturesReport for Windows</h2>
        <dl v-if="info.version" class="dl-meta">
          <div><dt>{{ $t('download.version') }}</dt><dd>{{ info.version }}</dd></div>
          <div v-if="info.released_at"><dt>{{ $t('download.releasedAt') }}</dt><dd>{{ info.released_at }}</dd></div>
          <div v-if="info.size_mb"><dt>{{ $t('download.size') }}</dt><dd>{{ formatSize(info.size_mb) }}</dd></div>
          <div v-if="info.sha256" class="dl-meta-wide"><dt>SHA-256</dt><dd class="mono">{{ info.sha256 }}</dd></div>
        </dl>
        <p v-if="info.release_notes" class="dl-notes">{{ info.release_notes }}</p>
      </div>
      <div class="dl-main-action">
        <a v-if="info.installer_url" class="primary-btn" :href="info.installer_url" rel="noopener">
          {{ $t('download.downloadBtn') }}
        </a>
        <button v-else class="disabled-btn" type="button" disabled>{{ $t('download.comingSoon') }}</button>
        <p class="dl-hint">{{ entitlementHint }}</p>
        <button v-if="!entitled" class="text-link" type="button" @click="router.push('/subscription')">
          {{ $t('download.goSubscribe') }}
        </button>
      </div>
    </section>
    <p v-if="loadError" class="error-text dl-error">{{ loadError }}</p>

    <!-- How it works -->
    <section class="dl-card">
      <p class="eyebrow">{{ $t('download.stepsTitle') }}</p>
      <ol class="dl-steps">
        <li>{{ $t('download.step1') }}</li>
        <li>{{ $t('download.step2') }}</li>
        <li>{{ $t('download.step3', { n: info.max_devices || 2 }) }}</li>
        <li>{{ $t('download.step4') }}</li>
        <li>{{ $t('download.step5', { days: info.offline_days || 7 }) }}</li>
      </ol>
    </section>

    <!-- System requirements -->
    <section class="dl-card">
      <p class="eyebrow">{{ $t('download.requirementsTitle') }}</p>
      <ul class="dl-req">
        <li>{{ $t('download.reqOs') }}</li>
        <li>{{ $t('download.reqGpu') }}</li>
        <li>{{ $t('download.reqRam') }}</li>
        <li>{{ $t('download.reqDisk') }}</li>
        <li>{{ $t('download.reqNetwork', { days: info.offline_days || 7 }) }}</li>
      </ul>

      <p class="eyebrow dl-sub-eyebrow">{{ $t('download.modelsTitle') }}</p>
      <p class="dl-hint">{{ $t('download.modelsDesc') }}</p>
      <div class="dl-table-wrap">
        <table class="dl-table">
          <thead>
            <tr>
              <th>{{ $t('download.modelPlan') }}</th>
              <th>{{ $t('download.modelName') }}</th>
              <th>{{ $t('download.modelSize') }}</th>
              <th>{{ $t('download.modelHardware') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in models" :key="m.id" :class="{ 'dl-advanced': m.advanced }">
              <td>
                {{ modelLabel(m) }}
                <span v-if="m.recommended" class="dl-badge">{{ $t('download.recommended') }}</span>
              </td>
              <td class="mono">{{ m.ollama_tag }}<span v-if="m.architecture" class="dl-arch"> · {{ m.architecture }}</span></td>
              <td>{{ m.size_approx ? $t('download.approx') : '' }}{{ m.size_gb }} GB</td>
              <td>{{ requirementText(m.requirements) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="manifest.embedding" class="dl-hint">
        {{ $t('download.embeddingNote', { tag: manifest.embedding.ollama_tag, size: formatGb(manifest.embedding.size_gb) }) }}
      </p>
    </section>

    <!-- My devices -->
    <section v-if="authState.token" class="dl-card">
      <p class="eyebrow">{{ $t('download.devicesTitle') }}</p>
      <p v-if="licenseStatus" class="dl-hint">
        {{ $t('download.devicesUsed', { used: licenseStatus.devices_used, max: licenseStatus.max_devices }) }}
      </p>
      <p v-if="!devices.length" class="dl-hint">{{ $t('download.noDevices') }}</p>
      <ul v-else class="dl-devices">
        <li v-for="d in devices" :key="d.id">
          <div>
            <strong>{{ d.device_name || $t('download.unnamedDevice') }}</strong>
            <span class="dl-device-meta">
              {{ $t('download.activatedAt') }} {{ formatDate(d.activated_at) }}
              · {{ $t('download.lastSeen') }} {{ formatDate(d.last_refresh_at) }}
            </span>
          </div>
          <button class="outline-btn" type="button" :disabled="busyDevice === d.id" @click="deactivate(d)">
            {{ $t('download.deactivate') }}
          </button>
        </li>
      </ul>
      <p v-if="deviceError" class="error-text">{{ deviceError }}</p>
    </section>

    <!-- Open source (AGPL-3.0) -->
    <section id="source" class="dl-card">
      <p class="eyebrow">{{ $t('download.sourceTitle') }}</p>
      <p class="dl-hint">{{ $t('download.sourceDesc') }}</p>
      <ul class="dl-links">
        <li>
          <a :href="info.source_url" target="_blank" rel="noopener noreferrer">{{ $t('download.sourceLink') }}</a>
          <span class="mono dl-url">{{ info.source_url }}</span>
        </li>
        <li v-if="info.upstream_url">
          <a :href="info.upstream_url" target="_blank" rel="noopener noreferrer">{{ $t('download.upstreamLink') }}</a>
          <span class="mono dl-url">{{ info.upstream_url }}</span>
        </li>
        <li>
          <a href="https://www.gnu.org/licenses/agpl-3.0.html" target="_blank" rel="noopener noreferrer">GNU AGPL-3.0</a>
        </li>
      </ul>
    </section>
  </main>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { authState } from '../store/auth'
import { hasDesktopEntitlement } from '../store/siteMode'
import { deactivateMyDevice, getDownloadInfo, getModelsManifest, getMyLicense } from '../api/license'

const router = useRouter()
const { t, locale } = useI18n()

const DEFAULT_SOURCE_URL = 'https://github.com/faustochou/FuturesReport'

const info = ref({ source_url: DEFAULT_SOURCE_URL })
const manifest = ref({})
const licenseStatus = ref(null)
const devices = ref([])
const loadError = ref('')
const deviceError = ref('')
const busyDevice = ref(null)

const models = computed(() => manifest.value.models || [])
const entitled = computed(() =>
  licenseStatus.value ? licenseStatus.value.active : hasDesktopEntitlement(authState.user)
)

const entitlementHint = computed(() => {
  if (!authState.token) return t('download.hintLogin')
  return entitled.value ? t('download.hintEntitled') : t('download.hintNotEntitled')
})

const modelLabel = (m) => {
  const label = m.label
  if (!label || typeof label === 'string') return label || m.id
  return label[locale.value] || label.en || m.id
}

const requirementText = (reqs) => {
  if (!Array.isArray(reqs) || !reqs.length) return '—'
  return reqs
    .map((r) => {
      const parts = []
      if (r.min_vram_gb) parts.push(t('download.vram', { n: r.min_vram_gb }))
      if (r.min_ram_gb) parts.push(t('download.ram', { n: r.min_ram_gb }))
      return parts.join(' + ')
    })
    .filter(Boolean)
    .join(t('download.or'))
}

const formatGb = (gb) => (gb == null ? '' : gb < 1 ? `${Math.round(gb * 1000)} MB` : `${gb} GB`)
const formatSize = (mb) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb} MB`)

const formatDate = (iso) => {
  if (!iso) return '—'
  const lang = locale.value === 'en' ? 'en-US' : locale.value === 'zh' ? 'zh-CN' : 'zh-TW'
  return new Date(iso).toLocaleDateString(lang, { year: 'numeric', month: 'short', day: 'numeric' })
}

const loadPublic = async () => {
  try {
    const [infoRes, modelsRes] = await Promise.all([getDownloadInfo(), getModelsManifest()])
    info.value = { ...infoRes.data, source_url: infoRes.data?.source_url || DEFAULT_SOURCE_URL }
    manifest.value = modelsRes.data || {}
  } catch (err) {
    loadError.value = err.message || t('download.loadFailed')
  }
}

const loadMine = async () => {
  if (!authState.token) return
  try {
    const res = await getMyLicense()
    licenseStatus.value = res.data?.status || null
    devices.value = res.data?.devices || []
  } catch {
    // 未登入或 token 過期：不顯示裝置清單
  }
}

const deactivate = async (device) => {
  if (!window.confirm(t('download.confirmDeactivate', { name: device.device_name || device.device_id }))) return
  deviceError.value = ''
  busyDevice.value = device.id
  try {
    await deactivateMyDevice(device.id)
    await loadMine()
  } catch (err) {
    deviceError.value = err.message || t('download.deactivateFailed')
  } finally {
    busyDevice.value = null
  }
}

onMounted(() => {
  loadPublic()
  loadMine()
})
</script>

<style scoped>
.dl-page {
  min-height: 100vh;
  padding: 0 0 60px;
  background: #f6f6f1;
  color: #111;
  font-family: 'JetBrains Mono', 'Noto Sans TC', monospace;
}

.dl-hero {
  text-align: center;
  padding: 48px 32px 32px;
}

.dl-hero h1 {
  margin: 8px 0 12px;
  font-size: clamp(28px, 5vw, 44px);
  font-weight: 800;
  letter-spacing: -0.02em;
}

.dl-desc {
  max-width: 680px;
  margin: 0 auto;
  color: #555;
  font-size: 15px;
  line-height: 1.7;
}

.eyebrow {
  margin: 0 0 6px;
  font-size: 11px;
  font-weight: 800;
  text-transform: uppercase;
  color: #666;
  letter-spacing: 0.08em;
}

.dl-card {
  display: grid;
  gap: 10px;
  width: calc(100% - 64px);
  max-width: 1020px;
  margin: 0 auto 20px;
  padding: 22px 24px;
  border: 1px solid #111;
  background: #fff;
}

.dl-main {
  grid-template-columns: 1fr auto;
  align-items: start;
  gap: 24px;
  box-shadow: 6px 6px 0 #111;
  border-width: 2px;
}

.dl-main h2 {
  margin: 0 0 10px;
  font-size: 24px;
  font-weight: 800;
}

.dl-main-action {
  display: grid;
  gap: 8px;
  justify-items: stretch;
  min-width: 240px;
}

.dl-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  margin: 0;
  font-size: 13px;
}

.dl-meta dt { color: #666; font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; }
.dl-meta dd { margin: 2px 0 0; font-weight: 800; }
.dl-meta-wide { flex-basis: 100%; }
.dl-meta-wide dd { font-weight: 400; word-break: break-all; font-size: 12px; }

.dl-notes {
  margin: 12px 0 0;
  font-size: 13px;
  color: #444;
  white-space: pre-line;
  line-height: 1.6;
}

.mono { font-family: 'JetBrains Mono', monospace; }

.primary-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 46px;
  padding: 0 20px;
  border: 2px solid #111;
  background: #111;
  color: #fff;
  font: inherit;
  font-size: 14px;
  font-weight: 800;
  text-decoration: none;
  cursor: pointer;
}

.disabled-btn {
  min-height: 46px;
  border: 1px solid #bbb;
  background: #eee;
  color: #999;
  font: inherit;
  font-size: 14px;
  font-weight: 800;
  cursor: not-allowed;
}

.outline-btn {
  min-height: 34px;
  padding: 0 14px;
  border: 1px solid #111;
  background: #fff;
  color: #111;
  font: inherit;
  font-size: 12px;
  font-weight: 800;
  cursor: pointer;
  flex: none;
}

.outline-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.text-link {
  background: none;
  border: none;
  color: #111;
  font: inherit;
  font-size: 13px;
  font-weight: 800;
  cursor: pointer;
  text-decoration: underline;
  padding: 0;
}

.dl-hint {
  margin: 0;
  font-size: 13px;
  color: #555;
  line-height: 1.6;
}

.dl-steps, .dl-req {
  margin: 0;
  padding-left: 20px;
  display: grid;
  gap: 8px;
  font-size: 14px;
  line-height: 1.6;
}

.dl-sub-eyebrow { margin-top: 14px; }

.dl-table-wrap { overflow-x: auto; }

.dl-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.dl-table th, .dl-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #e3e3dc;
  text-align: left;
  vertical-align: top;
}

.dl-table th {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: #666;
}

.dl-advanced td { color: #666; }
.dl-arch { color: #888; font-size: 12px; }

.dl-badge {
  margin-left: 6px;
  padding: 1px 6px;
  border: 1px solid #1a936f;
  background: #f1faf6;
  color: #116249;
  font-size: 11px;
  font-weight: 800;
}

.dl-devices {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
}

.dl-devices li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #ddd;
  font-size: 13px;
}

.dl-device-meta { display: block; color: #666; font-size: 12px; margin-top: 2px; }

.dl-links {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
  font-size: 14px;
}

.dl-links a { color: #111; font-weight: 800; }
.dl-url { margin-left: 8px; color: #666; font-size: 12px; word-break: break-all; }

.error-text { color: #d64545; font-size: 13px; font-weight: 800; margin: 0; }
.dl-error { text-align: center; margin: -8px 32px 16px; }

@media (max-width: 720px) {
  .dl-hero { padding: 32px 16px 24px; }
  .dl-card { width: calc(100% - 32px); padding: 18px 16px; }
  .dl-main { grid-template-columns: 1fr; }
  .dl-main-action { min-width: 0; }
  .dl-devices li { flex-direction: column; align-items: flex-start; }
}
</style>
