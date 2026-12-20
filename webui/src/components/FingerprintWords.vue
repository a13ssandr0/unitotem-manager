<template>
  <code class="fingerprint-words" :class="{small}" :title="hex" data-test="fingerprint-words">{{ words.join(' ') }}</code>
</template>

<script setup>
// A certificate fingerprint as words, for the human comparison; the hex form is the tooltip.
defineProps({
  words: {type: Array, default: () => []},
  hex: {type: String, default: ''},
  small: {type: Boolean, default: false},
})
</script>

<style scoped>
.fingerprint-words {
  display: block;
  font-size: 1.05rem;
  font-weight: 500;
  padding: 6px 8px;
  margin: 4px 0;
  border-radius: 4px;
  background: rgba(var(--v-theme-on-surface), 0.06);
}

.fingerprint-words.small {
  font-size: 0.85rem;
}
</style>
