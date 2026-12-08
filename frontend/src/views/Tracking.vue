<template>
  <div v-if="c">
    <div class="row"><h1 style="margin:0">Commande {{ c.number }}</h1><div class="spacer" /><span class="tag" :class="payTag">{{ PAY[c.payment_status] || c.payment_status }}</span></div>
    <p class="muted small">{{ when(c.created_at) }} · {{ MODES[c.mode] }} · Total {{ money(c.total) }}</p>
    <a v-if="c.payment_url" :href="c.payment_url" class="btn block" style="margin-bottom:1rem">Payer maintenant</a>
    <div v-for="o in c.orders" :key="o.id" class="card stack" style="margin-bottom:.8rem">
      <div class="row"><strong>{{ o.establishment.name }}</strong><div class="spacer" /><span class="tag" :class="tagOf(o.status)">{{ o.status_label }}</span></div>
      <div class="status-line"><span v-for="(s, i) in steps(o)" :key="s" :class="{ done: i < stepIndex(o), now: i === stepIndex(o) }">{{ s }}</span></div>
      <div v-for="l in o.lines" :key="l.id" class="row small"><span style="flex:1">{{ l.quantity }} × {{ l.name }}</span><span>{{ money(l.total) }}</span></div>
      <p v-if="o.delivery" class="small">🛵 {{ o.delivery.label }}<span v-if="o.delivery.courier?.display_name"> — {{ o.delivery.courier.display_name }}</span></p>
      <button v-if="o.can_cancel" class="btn ghost small" @click="cancel(o)">Annuler cette commande</button>
    </div>
    <p v-if="c.delivery_address?.address" class="small muted">Livraison : {{ c.delivery_address.address }} — {{ c.delivery_address.landmark }}</p>
    <p class="small muted">Cette page se met à jour toute seule.</p>
  </div>
  <p v-else-if="error" class="alert bad">{{ error }}</p>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, money, when } from '../api'
import { toast } from '../store'

const MODES = { delivery: 'Livraison', pickup: 'À emporter', dine_in: 'Sur place' }
const PAY = { pending: 'Paiement en attente', paid: 'Payé', unpaid: 'Non payé', refunded: 'Remboursé', partially_refunded: 'Remboursé en partie' }
const route = useRoute(), c = ref(null), error = ref('')
const tokenParam = () => route.query.t || localStorage.getItem(`yf_track_${route.params.number}`) || ''
const payTag = computed(() => ({ paid: 'ok', pending: 'warn', unpaid: 'bad' })[c.value?.payment_status] || '')
const tagOf = (s) => (['delivered', 'served', 'collected'].includes(s) ? 'ok' : ['cancelled', 'rejected'].includes(s) ? 'bad' : 'warn')
const steps = (o) => ['Reçue', 'Validée', 'En cuisine', o.mode === 'delivery' ? 'Livraison' : 'Prête', o.mode === 'delivery' ? 'Livrée' : 'Remise']
function stepIndex(o) {
  const s = o.status
  if (['delivered', 'served', 'collected'].includes(s)) return 5
  if (['handoff_to_transit', 'delivering', 'ready_for_pickup', 'awaiting_service', 'preparation_completed'].includes(s)) return 3
  if (s === 'in_preparation') return 2
  if (s === 'confirmed') return 1
  return 0
}
async function load() {
  try { c.value = await api(`/checkouts/${route.params.number}?t=${encodeURIComponent(tokenParam())}`) } catch (e) { error.value = e.message }
}
async function cancel(o) {
  const reason = prompt('Pourquoi annulez-vous ?', 'Je ne souhaite plus cette commande')
  if (!reason) return
  try { c.value = await api(`/orders/${o.number}/cancel`, { method: 'POST', body: { reason, tracking_token: tokenParam() } }); toast('Commande annulée, remboursement en cours') } catch (e) { toast(e.message, 'bad') }
}
let timer
onMounted(() => { load(); timer = setInterval(load, 15000) })
onBeforeUnmount(() => clearInterval(timer))
</script>
