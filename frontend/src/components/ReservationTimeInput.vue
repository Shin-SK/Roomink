<script setup>
import { halfWidthTime, timeChoices } from '../reservationTime.js'
defineOptions({ inheritAttrs: false })
defineProps({ label: String })
const value = defineModel({ set: halfWidthTime })
</script>

<template>
  <div class="time-entry">
    <input v-bind="$attrs" v-model="value" class="form-control" type="text" required>
    <select class="form-select" :aria-label="label + 'を選択'" v-model="value">
      <option v-if="!timeChoices.includes(value)" disabled :value="value">{{ value || '時刻' }}</option>
      <option v-for="time in timeChoices" :key="time">{{ time }}</option>
    </select>
  </div>
</template>

<style scoped>
.time-entry { position: relative; }
.time-entry input { padding-right: 34px; padding-left: 8px; }
.time-entry select {
  position: absolute; inset: 0 0 0 auto; width: 32px; height: 100%;
  padding: 0; color: transparent; background-position: center;
  border-radius: 0 6px 6px 0; cursor: pointer;
}
.time-entry option { color: #16392f; background: white; }
</style>
