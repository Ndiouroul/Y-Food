<template>
  <div>
    <div class="row"><h1 style="margin:0">Notifications</h1><div class="spacer" /><button class="btn ghost small" @click="readAll">Tout marquer comme lu</button></div>
    <p v-if="!items.length" class="muted">Rien de nouveau.</p>
    <component :is="n.link ? 'router-link' : 'div'" v-for="n in items" :key="n.id" :to="n.link || undefined" class="card" style="display:block;margin-top:.6rem;color:inherit" :style="n.read ? 'opacity:.7' : 'border-color:var(--brand)'">
      <div class="row"><strong>{{ n.title }}</strong><div class="spacer" /><span class="small muted">{{ when(n.created_at) }}</span></div>
      <div class="small" style="white-space:pre-line">{{ n.body }}</div>
    </component>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { api, when } from '../api'
import { refreshUnread } from '../store'
const items = ref([])
async function load() { items.value = (await api('/me/notifications')).items }
async function readAll() { await api('/me/notifications/read', { method: 'POST', body: {} }); await load(); refreshUnread() }
onMounted(load)
</script>
