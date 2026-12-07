<template>
  <div class="d-flex justify-center">
    <v-card class="ma-4" max-width="600" width="100%" :title="String($route.name)">
      <v-card-text>
        <div class="d-flex align-center flex-wrap ga-3">
          <v-switch
            :model-value="status?.choice === true"
            :disabled="!status || pending"
            label="Share anonymous usage data"
            color="primary"
            hide-details
            data-testid="telemetry-switch"
            @update:model-value="setChoice"
          ></v-switch>
          <v-chip size="small" label :color="status?.choice === true ? 'success' : undefined" variant="outlined"
                  data-testid="telemetry-state">{{ choiceLabel(status) }}</v-chip>
          <v-chip v-if="status && !status.configured" size="small" label variant="outlined">No receiving server</v-chip>
        </div>
        <v-btn class="mt-4" variant="text" prepend-icon="mdi-text-box-search-outline" data-testid="telemetry-show"
               @click="show">What is sent</v-btn>
      </v-card-text>
    </v-card>

    <v-dialog v-model="shown" max-width="600" scrollable>
      <v-card title="What is sent">
        <v-card-text>
          <pre v-if="text" class="telemetry-payload" data-testid="telemetry-payload">{{ text }}</pre>
          <div v-else-if="problem" data-testid="telemetry-problem">{{ problem }}</div>
          <div v-else>Loading…</div>
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" @click="shown = false">Close</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<script setup>
import {onUnmounted, ref, watch} from 'vue'
import {api} from '@/api'
import {choiceLabel, prettyPayload} from '@/telemetry-core'

// The server is the only source of the choice: the switch shows what the status says, and a change is shown only
// when the server pushes the status again.
const status = api.Settings.Telemetry.status.use({initial: null})

const pending = ref(false)
let pendingTimer = null

watch(status, () => {
  clearTimeout(pendingTimer)
  pending.value = false
})

const setChoice = (share) => {
  pending.value = true
  clearTimeout(pendingTimer)
  // A refused call sends an error instead of a new status: the switch is enabled again after a while
  pendingTimer = setTimeout(() => { pending.value = false }, 5000)
  api.Settings.Telemetry.set_choice({share: Boolean(share)})
}

// The exact next report, asked for when the dialog opens
const shown = ref(false)
const text = ref(null)
const problem = ref(null)

api.Settings.Telemetry.payload.on(data => {
  text.value = prettyPayload(data.text)
  problem.value = data.text === null ? data.problem : null
})

const show = () => {
  text.value = null
  problem.value = null
  shown.value = true
  api.Settings.Telemetry.payload()
}

onUnmounted(() => clearTimeout(pendingTimer))
</script>

<style scoped>
.telemetry-payload { white-space: pre-wrap; word-break: break-all; font-size: 0.8125rem; }
</style>
