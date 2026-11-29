<template>
  <div v-if="status && status.kind === 'pi' && status.supported" class="firmware-group">
    <v-divider class="my-4"></v-divider>
    <div class="text-subtitle-2 mb-1">Raspberry Pi</div>
    <v-table density="compact">
      <tbody>
        <template v-for="r in rows" :key="r.key">
          <tr v-if="smAndDown">
            <td class="row-name">{{ r.name }}</td>
          </tr>
          <tr v-if="smAndDown">
            <td>
              <div>{{ r.text }}</div>
              <div v-if="r.chips.length" class="d-flex flex-wrap ga-1 mt-1">
                <v-chip v-for="c in r.chips" :key="c.text" size="x-small" :color="c.color" :variant="c.variant">{{ c.text }}</v-chip>
              </div>
            </td>
          </tr>
          <tr v-else>
            <td class="row-name">{{ r.name }}</td>
            <td>{{ r.text }}</td>
            <td class="row-state text-right">
              <v-chip v-for="c in r.chips" :key="c.text" size="x-small" :color="c.color" :variant="c.variant" class="ml-1">{{ c.text }}</v-chip>
            </td>
          </tr>
        </template>
      </tbody>
    </v-table>

    <div v-if="blockers.length > 0" class="d-flex flex-wrap ga-1 mt-3">
      <v-chip v-for="blocker in blockers" :key="blocker" size="x-small" color="warning" variant="tonal">
        {{ blockerNames[blocker] ?? blocker }}
      </v-chip>
    </div>

    <ProgressLine v-if="busy" class="mt-4 firmware-progress" :percent="status.percent ?? null"
                  :label="opTitle + (phaseName ? ': ' + phaseName : '')"></ProgressLine>

    <v-alert v-if="errorText" type="error" variant="tonal" class="mt-4">
      {{ errorText }}
    </v-alert>

    <div class="d-flex flex-wrap justify-end ga-1 mt-2">
      <v-btn
        v-if="status.reboot_required && !status.restart_pending"
        variant="text"
        color="red"
        prepend-icon="mdi-restart"
        :disabled="busy || !canRestart"
        @click="restartDialog = true"
      >Restart</v-btn>
      <v-btn
        variant="text"
        color="primary"
        prepend-icon="mdi-download"
        :disabled="!canUpdate"
        @click="confirmDialog = true"
      >Update firmware</v-btn>
    </div>
    <v-dialog v-model="confirmDialog" max-width="420">
      <v-card :title="canRestart ? 'Update and restart?' : 'Update firmware?'">
        <v-card-text>
          <div>Do not power off during the update.</div>
          <div v-if="!canRestart">A restart is needed to finish.</div>
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" @click="confirmDialog = false">Cancel</v-btn>
          <v-btn variant="text" color="red" @click="applyUpdate">Update</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
    <v-dialog v-model="restartDialog" max-width="420">
      <v-card title="Restart now?">
        <v-card-text>The device will restart now.</v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" @click="restartDialog = false">Cancel</v-btn>
          <v-btn variant="text" color="red" @click="restart">Restart</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
/* name and state take only what they need, the version takes the rest */
.row-name, .row-state { width: 1%; white-space: nowrap; }
</style>

<script setup>
import {computed, onUnmounted, ref, watch} from 'vue'
import {useDisplay} from 'vuetify'
import {api, canCall, onOpen, useApiState} from '@/api'
import ProgressLine from '@/components/ProgressLine.vue'

// Below 960 px a row is two lines (name, then version and chips), as the slots are
const {smAndDown} = useDisplay()

// The failure of a command arrives as a window event (base.vue shows the message); this runs `callback` for the target's failures
function onApiError(target, callback) {
  const listener = e => { if (e.detail.target === target) callback(e.detail) }
  window.addEventListener('unitotem:api-error', listener)
  onUnmounted(() => window.removeEventListener('unitotem:api-error', listener))
}

// The server state is the only source: every change, the progress included, arrives as this pushed event
const status = useApiState('Settings/Firmware/status', {pick: 'status'})
const currentUser = api.Settings.Security.current_user.use()

const checking = ref(false)
const checkedBefore = ref(null)
const confirmDialog = ref(false)
const restartDialog = ref(false)

const files = computed(() => status.value?.files ?? null)
// A custom boot files set shows the package it came from
const filesText = computed(() => {
  const f = files.value
  if (f?.custom) return f.package ? `Custom (from ${f.package})` : 'Custom'
  return f?.installed || '-'
})
const eeprom = computed(() => status.value?.eeprom ?? null)
const blockers = computed(() => status.value?.blockers ?? [])
// The helper's failures are text, a failed operation is {error, error_code}: both are shown as the text
const applyError = ref('')
api.Settings.Firmware.apply.on(data => { applyError.value = data.result?.error ?? '' })
const errorText = computed(() => {
  const error = status.value?.error
  return (typeof error === 'string' ? error : (error?.error ?? '')) || applyError.value
})
const busy = computed(() => !!status.value?.op)
// The EEPROM is only applied when it is not staged already (`pending` is a restart that finishes it)
const applyFiles = computed(() => files.value?.update === true)
const applyEeprom = computed(() => eeprom.value?.update === true && !eeprom.value?.pending)
const canUpdate = computed(() => (applyFiles.value || applyEeprom.value) && !blockers.value.length && !busy.value)
const canRestart = computed(() => !!currentUser.value?.perms && canCall('Power/reboot', currentUser.value))

const blockerNames = {
  'under-voltage': 'Under-voltage',
  'pending-confirm': 'Trial boot pending',
  'not-writable': 'Boot partition read-only',
  busy: 'Busy',
  'no-power-info': 'No power info',
}
const phaseNames = {fetch: 'downloading', verify: 'verifying', stage: 'preparing', swap: 'activating', eeprom: 'EEPROM', done: 'done'}
const phaseName = computed(() => phaseNames[status.value?.phase] ?? status.value?.phase ?? '')
const opTitle = computed(() => (status.value?.op === 'check' ? 'Checking firmware' : 'Updating firmware'))

// What the running system carries is compared by the node by itself; the check looks in the Raspberry Pi archive for newer files
function runCheck() {
  checking.value = true
  applyError.value = ''
  checkedBefore.value = status.value?.checked_at ?? null
  api.Settings.Firmware.check({source: 'archive'})
}
// The Check updates button of the Updates card starts this check too and waits for it
defineExpose({runCheck, checking, busy})
// The rows of the table: the text, and the chips that say where it stands (the source names where an offered update comes from)
const rows = computed(() => {
  const f = files.value
  const e = eeprom.value
  const out = [{
    key: 'files', name: 'Firmware', text: filesText.value + (f?.update === true ? ` \u2192 ${f.available}` : ''),
    chips: [
      ...(f?.update === true ? [{text: 'Update available', color: 'primary'}] : []),
      ...(filesSource.value ? [{text: filesSource.value, variant: 'tonal'}] : (f?.update === false ? [{text: 'Up to date', color: 'green'}] : [])),
    ],
  }]
  if (e) {
    out.push({
      key: 'eeprom', name: 'EEPROM', text: (e.installed || '-') + (e.update === true && e.available ? ` \u2192 ${e.available}` : ''),
      chips: [
        ...(e.pending ? [{text: 'Restart pending', color: 'warning'}] : (e.update === true ? [{text: 'Update available', color: 'primary'}] : [])),
        ...(eepromSource.value ? [{text: eepromSource.value, variant: 'tonal'}] : (e.update === false ? [{text: 'Up to date', color: 'green'}] : [])),
      ],
    })
  }
  return out
})
// The chip names where the offered update comes from; the firmware row is preferred when both offer one
const sourceNames = {system: 'System', archive: 'Online'}
const filesSource = computed(() => (files.value?.update === true ? (sourceNames[files.value.source] ?? '') : ''))
const eepromSource = computed(() => (files.value?.update !== true && eeprom.value?.update === true ? (sourceNames[eeprom.value.source] ?? '') : ''))
// The check is done when the pushed status carries a new check time
watch(() => status.value?.checked_at, (at) => {
  if (checking.value && at !== checkedBefore.value) checking.value = false
})
onApiError('Settings/Firmware/check', () => { checking.value = false })
// An answer lost with the connection never comes: the check is not waited for after a reconnection
onOpen(() => { checking.value = false })

function applyUpdate() {
  confirmDialog.value = false
  applyError.value = ''
  api.Settings.Firmware.apply({files: applyFiles.value, eeprom: applyEeprom.value, restart: canRestart.value})
}

function restart() {
  restartDialog.value = false
  api.Power.reboot()
}
</script>
