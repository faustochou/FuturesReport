<template>
  <!-- 桌面版取代 AuthPanel：顯示授權與目前的本機模型 -->
  <button class="dk-badge" type="button" :title="title" @click="go">
    <span class="dk-dot" :class="{ ready: ready }"></span>
    <span class="dk-badge-label">{{ label }}</span>
  </button>
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { authState } from '../store/auth'
import { desktopState } from '../store/desktop'

const router = useRouter()
const { t } = useI18n()

const licensed = computed(() => desktopState.license?.state === 'active')
const model = computed(() => authState.user?.llm?.model)
const ready = computed(() => licensed.value && !!model.value)
const label = computed(() => {
  if (!licensed.value) return t('desktop.badgeLocked')
  return model.value || t('desktop.badgeNoModel')
})
const title = computed(() => desktopState.license?.username || '')
const go = () => router.push(licensed.value ? '/desktop/models' : '/desktop/activate')
</script>

<style scoped>
.dk-badge {
  display: inline-flex; align-items: center; gap: 8px;
  height: 36px; padding: 0 12px; border: 1px solid #111; background: #fff; color: #111;
  font-family: 'JetBrains Mono', 'Noto Sans TC', monospace; font-size: 12px; font-weight: 800; cursor: pointer;
}
.dk-dot { width: 8px; height: 8px; border-radius: 50%; background: #d97706; }
.dk-dot.ready { background: #16a34a; }
.dk-badge-label { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
