<template>
  <div>
    <div class="row"><h1 style="margin:0">{{ TITLES[board] }}</h1><span class="muted">{{ estName }}</span><div class="spacer" />
      <button class="btn ghost small" @click="load">Actualiser</button></div>
    <p v-if="!items.length" class="muted" style="margin-top:1rem">Rien à traiter pour le moment.</p>
    <div class="grid" style="margin-top:1rem">
      <div v-for="o in items" :key="o.id" class="card stack">
        <div class="row"><strong>{{ o.number }}</strong><div class="spacer" /><span class="tag warn">{{ o.status_label }}</span></div>
        <div class="small muted">{{ MODES[o.mode] }}<span v-if="o.table_label"> · Table {{ o.table_label }}</span> · {{ when(o.created_at) }}</div>
        <div class="small">{{ o.customer_name }} <a v-if="o.customer_phone" :href="`tel:${o.customer_phone}`">{{ o.customer_phone }}</a></div>
        <div v-for="l in o.lines" :key="l.id" class="row small"><span style="flex:1"><b>{{ l.quantity }}</b> × {{ l.name }}</span><span v-if="l.notes" class="muted">{{ l.notes }}</span></div>
        <div class="row small"><span>Paiement</span><div class="spacer" /><span class="tag" :class="o.payment_status === 'paid' ? 'ok' : 'warn'">{{ o.payment_status === 'paid' ? 'Payé' : 'Non payé' }}</span></div>
        <div v-if="o.delivery" class="small">🛵 {{ o.delivery.label }}</div>
        <div class="row">
          <button v-for="a in actionsFor(o)" :key="a.key" class="btn small" :class="a.cls" @click="act(o, a)">{{ a.label }}</button>
        </div>
      </div>
    </div>
  </div>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, when } from '../../api'
import { store, toast } from '../../store'

const TITLES = { caisse: 'Caisse', cuisine: 'Cuisine', service: 'Service', retrait: 'Retrait', livraison: 'Livraisons' }
const MODES = { delivery: '🛵 Livraison', pickup: '🛍️ À emporter', dine_in: '🍽️ Sur place' }
const route = useRoute(), id = route.params.id, board = route.params.board
const items = ref([])
const estName = computed(() => store.user?.workplaces.find((w) => w.id === id)?.name || '')
function actionsFor(o) {
  const s = o.status
  if (board === 'caisse') return [{ key: 'confirm', label: 'Valider (plats disponibles)', cls: 'ok' }, { key: 'reject', label: 'Refuser', cls: 'danger', ask: 'Motif du refus' }]
  if (board === 'cuisine') return s === 'confirmed' ? [{ key: 'start_preparation', label: 'Commencer la préparation' }] : [{ key: 'complete_preparation', label: 'Préparation terminée', cls: 'ok' }]
  if (board === 'service') return [{ key: 'serve', label: 'Servi', cls: 'ok' }]
  if (board === 'retrait') return [{ key: 'hand_pickup', label: 'Remis au client', cls: 'ok' }]
  if (board === 'livraison') return [{ key: 'transit_handoff', label: 'Remis au livreur', cls: 'ok' }, { key: 'incident', label: 'Incident', cls: 'danger', ask: 'Décrivez l\'incident' }]
  return []
}
async function load() {
  try { items.value = (await api(`/pro/establishments/${id}/orders?board=${board}`)).items } catch (e) { toast(e.message, 'bad') }
}
async function act(o, a) {
  const body = {}
  if (a.ask) { const r = prompt(a.ask); if (!r) return; body.reason = r }
  try { await api(`/pro/establishments/${id}/orders/${o.id}/${a.key}`, { method: 'POST', body }); toast('C\'est fait'); await load() } catch (e) { toast(e.message, 'bad') }
}
let timer
onMounted(() => { load(); timer = setInterval(load, 10000) })
onBeforeUnmount(() => clearInterval(timer))
</script>
