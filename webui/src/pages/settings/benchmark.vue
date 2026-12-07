<template>
  <div class="d-flex justify-center flex-column align-center">
    <v-card
      class="ma-4"
      max-width="960"
      style="width: calc(100% - 32px)"
      :title="String($route.name)"
    >
      <v-card-text>
        <ProgressLine v-if="running" class="mb-4 bench-progress" :percent="progress.percent"
                      :label="progress.label" :caption="progress.caption"></ProgressLine>

        <template v-if="report">
          <div class="text-body-2 bench-hardware">{{ hardware }}</div>
          <v-table density="compact" class="mt-2 bench-table">
            <thead>
              <tr>
                <th>Test</th>
                <th>Result</th>
                <th>CPU (cores)</th>
                <th>Path</th>
                <th>Verdict</th>
                <th>Reference</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td class="text-no-wrap">{{ row.label }}</td>
                <td class="text-no-wrap">{{ row.result }}</td>
                <td>{{ row.cores }}</td>
                <td>{{ row.path }}</td>
                <td>
                  <v-chip size="small" label variant="flat" :color="row.verdict.color">{{ row.verdict.label }}</v-chip>
                </td>
                <td class="text-no-wrap">
                  <span v-if="row.reference" class="d-inline-flex align-center ga-1">
                    <v-icon :icon="row.reference.icon" :color="row.reference.color" size="small"></v-icon>
                    <span class="text-caption">{{ row.reference.text }}</span>
                  </span>
                  <span v-else>-</span>
                </td>
              </tr>
            </tbody>
          </v-table>

          <v-expansion-panels v-if="modes.length" variant="accordion" class="mt-4">
            <v-expansion-panel title="Output modes">
              <v-expansion-panel-text>
                <div v-for="mode in modes" :key="mode.text" :class="{'font-weight-bold': mode.current}">
                  {{ mode.text }}<span v-if="mode.current"> (current)</span>
                </div>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>

          <v-alert v-if="finish" type="warning" variant="tonal" class="mt-4 bench-finish">{{ finish }}</v-alert>
        </template>
        <div v-else class="text-medium-emphasis">No report yet</div>
      </v-card-text>

      <v-card-actions class="flex-wrap justify-end">
        <span v-if="start.reason" class="text-caption text-medium-emphasis bench-reason mr-2">{{ start.reason }}</span>
        <v-spacer></v-spacer>
        <v-btn
          variant="text"
          color="primary"
          prepend-icon="mdi-download"
          tag="a"
          :href="downloadHref || undefined"
          :download="downloadName || undefined"
          :disabled="!downloadHref"
        >Download report</v-btn>
        <v-btn
          variant="text"
          color="red"
          prepend-icon="mdi-delete"
          :disabled="!canManage || !report || running"
          @click="remove(selectedId)"
        >Delete</v-btn>
        <v-btn
          variant="text"
          color="warning"
          prepend-icon="mdi-cancel"
          :disabled="!canManage || !running"
          @click="api.Settings.Benchmark.abort()"
        >Abort</v-btn>
        <v-btn
          variant="text"
          color="primary"
          prepend-icon="mdi-speedometer"
          :disabled="!canManage || start.disabled"
          @click="api.Settings.Benchmark.start()"
        >Run benchmark</v-btn>
      </v-card-actions>
    </v-card>

    <v-card v-if="reportItems.length" class="ma-4 mt-0" max-width="960" style="width: calc(100% - 32px)" title="Reports">
      <v-list density="compact">
        <v-list-item
          v-for="item in reportItems"
          :key="item.id"
          :title="item.title"
          :subtitle="item.subtitle"
          :active="item.id === selectedId"
          class="bench-report"
          @click="selectReport(item.id)"
        >
          <template v-slot:append>
            <v-btn icon="mdi-delete" variant="text" size="small" title="Delete" :disabled="!canManage || running"
                   @click.stop="remove(item.id)"></v-btn>
          </template>
        </v-list-item>
      </v-list>
    </v-card>
  </div>
</template>

<script setup>
import {computed, ref, watch} from 'vue'
import {api, canCall, onApi, onOpen, useApiState} from '@/api'
import ProgressLine from '@/components/ProgressLine.vue'
import {
  buildRows, finishText, hardwareLine, modeRows, progressView, reportFileName, reportListItem, reportPath, startState,
} from '@/benchmark-core.js'

// The page is for administrators; the buttons still follow the permission the server declares for the call
const currentUser = api.Settings.Security.current_user.use()
const canManage = computed(() => !!currentUser.value?.perms && canCall('Settings/Benchmark/start', currentUser.value))

// Pushed by the server on every change: the run, its progress and the list of reports
const status = useApiState('Settings/Benchmark/status', {pick: 'status'})
const running = computed(() => !!status.value?.running)
const start = computed(() => startState(status.value, canManage.value))
const progress = computed(() => progressView(status.value?.progress))
const reports = computed(() => status.value?.reports ?? [])
const reportItems = computed(() => reports.value.map(reportListItem))

// The newest report is shown; a report picked by hand stays until it is deleted or a newer one appears
const selectedId = ref(null)
const report = ref(null)
let lastNewest = null
watch(reports, list => {
  const newest = list[0]?.id ?? null
  if (newest !== lastNewest || !list.some(r => r.id === selectedId.value)) selectReport(newest)
  lastNewest = newest
}, {immediate: true})

function selectReport(id) {
  selectedId.value = id
  report.value = null
  loadReport()
}

// The report comes as a reply to its request; a reply for a report picked before is ignored
function loadReport() {
  if (selectedId.value) api.Settings.Benchmark.report({id: selectedId.value})
}
onApi('Settings/Benchmark/report', data => {
  if (data.report?.id === selectedId.value) report.value = data.report
})
// An answer lost with the connection never comes: the report is asked again after a reconnection
onOpen(loadReport)

function remove(id) {
  if (id) api.Settings.Benchmark.delete({id})
}

const rows = computed(() => buildRows(report.value))
const modes = computed(() => modeRows(report.value?.output))
const hardware = computed(() => hardwareLine(report.value))
const finish = computed(() => finishText(report.value))
const downloadHref = computed(() => (report.value ? reportPath(report.value.id) : null))
const downloadName = computed(() => (report.value ? reportFileName(report.value.id) : ''))
</script>

<style scoped>
.bench-table th, .bench-table td { white-space: nowrap; }
</style>
