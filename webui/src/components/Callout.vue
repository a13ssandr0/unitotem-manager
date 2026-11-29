<template>
  <div class="callout" :class="`callout-${type}`" role="note">
    <div class="callout-title"><v-icon size="18" class="callout-icon">{{ ICONS[type] }}</v-icon>{{ title }}</div>
    <div class="callout-text"><slot></slot></div>
  </div>
</template>

<script setup>
/** A call-out block after the alerts of Markdown (Note, Tip, Important, Warning, Caution): a coloured bar, an icon with the title, the text. */
defineProps({
  type: {type: String, default: 'note', validator: v => ['note', 'tip', 'important', 'warning', 'caution'].includes(v)},
  title: {type: String, required: true},
})
const ICONS = {
  note: 'mdi-information-outline', tip: 'mdi-lightbulb-on-outline', important: 'mdi-message-alert-outline',
  warning: 'mdi-alert-outline', caution: 'mdi-alert-octagon-outline',
}
</script>

<style scoped>
.callout { --callout: var(--v-theme-info); border-left: 4px solid rgb(var(--callout)); background: rgba(var(--callout), 0.08); border-radius: 0 4px 4px 0; padding: 8px 16px; margin-bottom: 16px; }
.callout-note { --callout: var(--v-theme-info); }
.callout-tip { --callout: var(--v-theme-success); }
.callout-important { --callout: var(--v-theme-primary); }
.callout-warning { --callout: var(--v-theme-warning); }
.callout-caution { --callout: var(--v-theme-error); }
.callout-title { display: flex; align-items: center; gap: 8px; font-size: 0.875rem; font-weight: 500; color: rgb(var(--callout)); }
.callout-text { margin-top: 4px; font-size: 0.875rem; line-height: 1.25rem; }
</style>
