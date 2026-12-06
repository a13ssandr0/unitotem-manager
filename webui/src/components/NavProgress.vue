<template>
  <div v-if="current" class="nav-progress" :class="{'nav-progress-ring': compact}" role="button" tabindex="0" :title="`${current.title}${percent != null ? ' ' + Math.round(percent) + '%' : ''}`"
       @click="open" @keydown.enter="open">
    <v-progress-circular v-if="compact" :model-value="percent ?? 0" :indeterminate="percent == null" size="28" width="3"
                         color="primary">
      <small v-if="percent != null" class="nav-progress-small">{{ Math.round(percent) }}</small>
    </v-progress-circular>
    <ProgressLine v-else :percent="percent" :label="current.title" class="nav-progress-line"></ProgressLine>
  </div>
</template>

<script setup>
/**
 * The operation in progress (a notification with a bar) in the empty part of the navbar, as the status bar of an IDE shows its tasks:
 * the title, the percentage and a thin bar; a click opens what the notification points to. Below 1280 px only a ring, next to the toolbar icons, so that the title keeps its room.
 */
import {computed} from 'vue'
import {useRouter} from 'vue-router'
import {useDisplay} from 'vuetify'
import {api} from '@/api'
import {activate} from '@/notifications'
import {uploadState} from '@/utils/bundleUpload.js'
import ProgressLine from '@/components/ProgressLine.vue'

const router = useRouter()
const {lgAndUp} = useDisplay()
const items = api.Notifications.list.use({pick: 'notifications', initial: []})
// the upload of a file (only the browser knows of it), else the first operation of the node that has a bar
const current = computed(() => uploadState.active
  ? {title: 'Uploading', progress: uploadState.percent, link: '/settings/updates', id: 'upload'}
  : (items.value.find(n => n.progress != null) ?? null))
const percent = computed(() => (current.value && current.value.progress >= 0) ? current.value.progress : null)
const compact = computed(() => !lgAndUp.value)
function open() {
  if (current.value.id === 'upload') router.push(current.value.link)
  else activate(current.value, router)
}
</script>

<style scoped>
.nav-progress { flex: 0 1 320px; min-width: 0; margin: 0 16px; cursor: pointer; }
.nav-progress-ring { flex: 0 0 auto; margin: 0 8px; display: flex; align-items: center; }
.nav-progress-line { width: 100%; }
.nav-progress-line :deep(.md-progress-head) { margin-bottom: 4px; }
.nav-progress-line :deep(.md-progress-label) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nav-progress-small { font-size: 0.6rem; }
</style>
