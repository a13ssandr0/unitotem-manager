<template>
  <div class="md-progress" role="progressbar" :aria-valuenow="percent ?? undefined" aria-valuemin="0" aria-valuemax="100">
    <div v-if="label || (showValue && percent != null)" class="md-progress-head">
      <span class="md-progress-label">{{ label }}</span>
      <span v-if="showValue && percent != null" class="md-progress-value">{{ Math.round(percent) }}%</span>
    </div>
    <v-progress-linear :model-value="percent ?? 0" :indeterminate="percent == null" height="4" rounded
                       color="primary" bg-color="primary" bg-opacity="0.24"></v-progress-linear>
    <div v-if="caption" class="md-progress-caption">{{ caption }}</div>
  </div>
</template>

<script setup>
/**
 * Linear progress indicator after Material Design: a thin rounded track, the label and the percentage outside the bar, never inside it.
 * `percent` is null while the length is unknown (the indeterminate animation).
 */
defineProps({
  percent: {type: Number, default: null},
  label: {type: String, default: ''},
  caption: {type: String, default: ''},
  showValue: {type: Boolean, default: true},
})
</script>

<style scoped>
.md-progress-head { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; margin-bottom: 8px; font-size: 0.875rem; line-height: 1.25rem; }
.md-progress-value { font-variant-numeric: tabular-nums; color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity)); }
.md-progress-caption { margin-top: 4px; font-size: 0.75rem; line-height: 1rem; color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity)); }
.md-progress :deep(.v-progress-linear__determinate), .md-progress :deep(.v-progress-linear__indeterminate .v-progress-linear__indeterminate) { border-radius: 2px; }
</style>
