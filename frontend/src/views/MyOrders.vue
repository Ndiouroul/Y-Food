<template>
  <div>
    <h1>Mes commandes</h1>
    <p v-if="!items.length" class="muted">Aucune commande pour le moment.</p>
    <router-link v-for="c in items" :key="c.number" :to="`/commandes/${c.number}`" class="card row" style="margin-bottom:.6rem;color:inherit">
      <div style="flex:1"><strong>{{ c.number }}</strong><div class="small muted">{{ when(c.created_at) }} · {{ c.orders.map((o) => o.establishment.name).join(', ') }}</div></div>
      <div class="right"><b>{{ money(c.total) }}</b><div class="small muted">{{ c.orders[0]?.status_label }}</div></div>
    </router-link>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { api, money, when } from '../api'
const items = ref([])
onMounted(async () => { items.value = (await api('/me/checkouts')).items })
</script>
