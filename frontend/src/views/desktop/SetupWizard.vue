<template>
  <main class="dk-page">
    <section class="dk-hero">
      <p class="dk-eyebrow">{{ firstRun ? $t('desktop.setupEyebrow') : $t('desktop.modelsEyebrow') }}</p>
      <h1>{{ $t('desktop.setupTitle') }}</h1>
      <p class="dk-desc">{{ $t('desktop.setupDesc') }}</p>
    </section>

    <p v-if="loadError" class="dk-card dk-alert">
      {{ loadError }}
      <button class="dk-outline-btn" type="button" @click="load(true)">{{ $t('desktop.retry') }}</button>
    </p>

    <template v-if="data">
      <p v-if="!data.ollama_reachable" class="dk-card dk-alert">{{ $t('desktop.ollamaDown') }}</p>

      <!-- 1. 硬體 -->
      <section class="dk-card">
        <p class="dk-eyebrow">1 · {{ $t('desktop.hwTitle') }}</p>
        <ul class="dk-list">
          <li v-for="g in data.hardware.gpus" :key="g.name">
            <strong>{{ g.name }}</strong> · {{ $t('desktop.vram', { n: g.vram_gb }) }}
          </li>
          <li v-if="!data.hardware.gpus.length" class="dk-warn-text">{{ $t('desktop.noGpu') }}</li>
          <li>{{ $t('desktop.ram', { n: data.hardware.ram_gb }) }}</li>
        </ul>
        <p v-if="!data.recommendation.fits" class="dk-warn-text">{{ $t('desktop.insufficientWarn') }}</p>
      </section>

      <!-- 2. 模型 -->
      <section class="dk-card dk-card--main">
        <p class="dk-eyebrow">2 · {{ $t('desktop.modelsTitle') }}</p>

        <div class="dk-model dk-model--embedding">
          <div class="dk-model-info">
            <strong>{{ $t('desktop.embeddingTitle') }}</strong>
            <span class="dk-muted">{{ data.embedding.ollama_tag }} · {{ $t('desktop.size', { n: data.embedding.size_gb ?? '0.6' }) }}</span>
          </div>
          <div class="dk-model-actions">
            <span v-if="data.embedding.installed" class="dk-pill dk-pill--ok">{{ $t('desktop.installed') }}</span>
            <template v-else>
              <PullStatus :pull="pullOf(data.embedding.ollama_tag)" />
              <button v-if="!isPulling(data.embedding.ollama_tag)" class="dk-outline-btn" type="button"
                      :disabled="!data.ollama_reachable" @click="pull(data.embedding.ollama_tag)">
                {{ $t('desktop.download') }}
              </button>
            </template>
          </div>
        </div>

        <div v-for="m in visibleModels" :key="m.ollama_tag" class="dk-model"
             :class="{ 'dk-model--selected': data.selected === m.ollama_tag }">
          <div class="dk-model-info">
            <strong>
              {{ label(m) }}
              <span v-if="m.ollama_tag === data.recommendation.ollama_tag" class="dk-pill dk-pill--rec">{{ $t('desktop.recommended') }}</span>
            </strong>
            <span class="dk-muted">
              {{ m.ollama_tag }}<template v-if="m.architecture"> · {{ m.architecture }}</template>
              · {{ $t('desktop.size', { n: m.size_gb }) }}
            </span>
            <span :class="m.fits ? 'dk-ok-text' : 'dk-warn-text'">{{ m.fits ? $t('desktop.fits') : $t('desktop.notFits') }}</span>
          </div>
          <div class="dk-model-actions">
            <template v-if="m.installed">
              <span v-if="data.selected === m.ollama_tag" class="dk-pill dk-pill--ok">{{ $t('desktop.inUse') }}</span>
              <button v-else class="dk-primary-btn dk-btn-sm" type="button" :disabled="busy" @click="select(m.ollama_tag)">
                {{ $t('desktop.use') }}
              </button>
              <button class="dk-text-btn dk-danger" type="button" :disabled="busy" @click="remove(m.ollama_tag)">
                {{ $t('desktop.delete') }}
              </button>
            </template>
            <template v-else>
              <PullStatus :pull="pullOf(m.ollama_tag)" />
              <button v-if="!isPulling(m.ollama_tag)" class="dk-outline-btn" type="button"
                      :disabled="!data.ollama_reachable" @click="pull(m.ollama_tag)">
                {{ $t('desktop.download') }}
              </button>
            </template>
          </div>
        </div>

        <button v-if="hasAdvanced" class="dk-text-btn" type="button" @click="showAdvanced = !showAdvanced">
          {{ showAdvanced ? $t('desktop.hideAdvanced') : $t('desktop.showAdvanced') }}
        </button>
        <p v-if="actionError" class="dk-error">{{ actionError }}</p>
      </section>

      <!-- 3. 存放位置 -->
      <section class="dk-card">
        <p class="dk-eyebrow">3 · {{ $t('desktop.storageTitle') }}</p>
        <p class="dk-text">{{ $t('desktop.storageDesc') }}</p>
        <p class="dk-muted">{{ $t('desktop.storageCurrent') }}：{{ data.models_dir || $t('desktop.storageDefault') }}</p>
        <ul class="dk-list dk-disks">
          <li v-for="d in data.hardware.disks" :key="d.mountpoint">
            <button class="dk-text-btn" type="button" @click="dirInput = suggestDir(d.mountpoint)">{{ d.mountpoint }}</button>
            <span class="dk-muted">{{ $t('desktop.freeSpace', { n: d.free_gb }) }}</span>
          </li>
        </ul>
        <form class="dk-inline-form" @submit.prevent="saveDir">
          <input v-model.trim="dirInput" :placeholder="$t('desktop.chooseFolder')" />
          <button class="dk-outline-btn" type="submit" :disabled="!dirInput || busy">{{ $t('desktop.saveFolder') }}</button>
        </form>
        <p v-if="dirMessage" class="dk-ok-text">{{ dirMessage }}</p>
        <p v-if="dirError" class="dk-error">{{ dirError }}</p>
      </section>

      <section class="dk-card dk-card--plain">
        <div class="dk-actions">
          <button class="dk-primary-btn" type="button" :disabled="!data.setup_complete" @click="finish">
            {{ firstRun ? $t('desktop.finish') : $t('desktop.backToApp') }}
          </button>
          <button class="dk-text-btn" type="button" @click="router.push('/desktop/activate')">{{ $t('desktop.licenceLink') }}</button>
        </div>
        <p v-if="!data.setup_complete" class="dk-muted dk-small">{{ $t('desktop.finishHint') }}</p>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, defineComponent, h, onBeforeUnmount, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  deleteLocalModel,
  getLocalModels,
  getPullProgress,
  pullLocalModel,
  selectLocalModel,
  setModelsDir
} from '../../api/desktop'
import { adoptSession, authState } from '../../store/auth'
import { loadDesktopStatus } from '../../store/desktop'
import './desktop.css'

const props = defineProps({ firstRun: { type: Boolean, default: false } })

const router = useRouter()
const { t, locale } = useI18n()

const data = ref(null)
const loadError = ref('')
const actionError = ref('')
const busy = ref(false)
const pulls = ref([])
const showAdvanced = ref(false)
const dirInput = ref('')
const dirMessage = ref('')
const dirError = ref('')
let timer = null

const PullStatus = defineComponent({
  props: { pull: Object },
  setup(p) {
    return () => {
      const pl = p.pull
      if (!pl) return null
      if (pl.state === 'error') return h('span', { class: 'dk-error' }, t('desktop.downloadFailed', { error: pl.error }))
      if (pl.state === 'done') return h('span', { class: 'dk-ok-text' }, t('desktop.downloadDone'))
      const pct = pl.total ? Math.floor((pl.completed / pl.total) * 100) : 0
      return h('span', { class: 'dk-progress' }, [
        h('span', { class: 'dk-progress-bar', style: { width: `${pct}%` } }),
        h('span', { class: 'dk-progress-label' }, t('desktop.downloading', { pct }))
      ])
    }
  }
})

const visibleModels = computed(() =>
  (data.value?.models || []).filter((m) => showAdvanced.value || !m.advanced || m.installed)
)
const hasAdvanced = computed(() => (data.value?.models || []).some((m) => m.advanced && !m.installed))

const label = (m) => m.label?.[locale.value] || m.label?.en || m.id || m.ollama_tag
const pullOf = (tag) => pulls.value.find((p) => p.tag === tag)
const isPulling = (tag) => pullOf(tag)?.state === 'running'

const load = async (refreshManifest = false) => {
  loadError.value = ''
  try {
    const res = await getLocalModels(refreshManifest)
    data.value = res.data
    pulls.value = res.data.pulls || []
    schedulePolling()
  } catch (err) {
    loadError.value = err.isNetworkError ? t('desktop.backendDown') : err.message
  }
}

const schedulePolling = () => {
  if (timer || !pulls.value.some((p) => p.state === 'running')) return
  timer = setInterval(async () => {
    try {
      const res = await getPullProgress()
      const before = pulls.value.filter((p) => p.state === 'running').length
      pulls.value = res.data.pulls || []
      const running = pulls.value.filter((p) => p.state === 'running').length
      if (running < before) await load()
      if (!running) stopPolling()
    } catch {
      // 暫時連不上時下一輪再試
    }
  }, 1000)
}

const stopPolling = () => {
  if (timer) clearInterval(timer)
  timer = null
}

const startPull = async (tag) => {
  const res = await pullLocalModel(tag)
  pulls.value = [...pulls.value.filter((p) => p.tag !== tag), res.data]
}

const pull = async (tag) => {
  actionError.value = ''
  try {
    // 向量模型是必要的，下載主要模型時一併下載
    const emb = data.value.embedding
    if (tag !== emb.ollama_tag && !emb.installed && !isPulling(emb.ollama_tag)) {
      await startPull(emb.ollama_tag)
    }
    await startPull(tag)
    schedulePolling()
  } catch (err) {
    actionError.value = err.message
  }
}

const select = async (tag) => {
  actionError.value = ''
  busy.value = true
  try {
    const res = await selectLocalModel(tag)
    adoptSession(authState.token, res.data.user)
    await load()
    await loadDesktopStatus(true)
  } catch (err) {
    actionError.value = err.message
  } finally {
    busy.value = false
  }
}

const remove = async (tag) => {
  if (!window.confirm(t('desktop.deleteConfirm', { tag }))) return
  actionError.value = ''
  busy.value = true
  try {
    await deleteLocalModel(tag)
    await load()
    await loadDesktopStatus(true)
  } catch (err) {
    actionError.value = err.message
  } finally {
    busy.value = false
  }
}

const suggestDir = (mount) => `${mount.replace(/[\\/]+$/, '')}\\FuturesReport\\models`

const saveDir = async () => {
  dirMessage.value = ''
  dirError.value = ''
  busy.value = true
  try {
    await setModelsDir(dirInput.value)
    dirMessage.value = t('desktop.restartNeeded')
    await load()
  } catch (err) {
    dirError.value = err.message
  } finally {
    busy.value = false
  }
}

const finish = async () => {
  await loadDesktopStatus(true)
  router.push('/launch')
}

onBeforeUnmount(stopPolling)
load()
</script>
