<template>
  <div class="telemetry-choice">
    <p class="mb-4">{{ NOTICE }}</p>
    <div class="d-flex ga-3">
      <v-btn class="flex-1-1" size="large" variant="outlined" color="primary" :disabled="busy"
             data-testid="telemetry-share" @click="emit('choose', true)">Share</v-btn>
      <v-btn class="flex-1-1" size="large" variant="outlined" color="primary" :disabled="busy"
             data-testid="telemetry-decline" @click="emit('choose', false)">Do not share</v-btn>
    </div>
  </div>
</template>

<script setup>
import {NOTICE} from '@/telemetry-core'

// Two equal buttons, neither preselected: the answer is explicit
defineProps({busy: {type: Boolean, default: false}})
const emit = defineEmits(['choose'])
</script>
