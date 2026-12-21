<script setup>
import SupportAssistant from './components/SupportAssistant.vue'

const isStaging = import.meta.env.VITE_ROOMINK_ENV === 'staging'
if (typeof document !== 'undefined') {
  document.documentElement.classList.toggle('is-staging-env', isStaging)
}
</script>

<template>
  <div class="app-root" :class="{ 'has-staging-banner': isStaging }">
    <div v-if="isStaging" class="staging-banner" role="status">
      STAGING｜検証環境・実データではありません
    </div>
    <router-view />
    <SupportAssistant />
  </div>
</template>

<style scoped>
.app-root {
  --staging-banner-height: 0px;
}

.app-root.has-staging-banner {
  --staging-banner-height: 28px;
  padding-top: var(--staging-banner-height);
}

.staging-banner {
  position: fixed;
  inset: 0 0 auto 0;
  z-index: 10000;
  height: var(--staging-banner-height, 28px);
  padding: 0 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #7c3aed;
  color: #fff;
  font-size: 12px;
  font-weight: 800;
  line-height: 1;
  letter-spacing: .04em;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  box-shadow: 0 2px 8px rgb(31 20 61 / 22%);
}
</style>
