<template>
  <!-- Package de l'établissement : chaque établissement contracte le sien ; le coût va dans sa comptabilité. -->
  <div v-if="p" class="stack">
    <div class="card stack">
      <div class="row"><h2 style="margin:0">Package : {{ p.current.name }}</h2>
        <span v-if="p.granted" class="tag ok">Accordé par Y-Food</span><div class="spacer" />
        <span v-if="p.ends_at" class="small muted">Valable jusqu'au {{ when(p.ends_at) }}</span></div>
      <p class="small muted" style="margin:0">Vos clients paient à chaque vente ; le package donne la visibilité de cet établissement
        (ses plats passent avant ceux des packages inférieurs) et ses capacités. Son prix est imputé à la comptabilité de cet établissement.</p>
      <div class="grid">
        <div v-for="u in USAGE" :key="u[0]" class="card small">
          <div class="muted">{{ u[1] }}</div>
          <b style="font-size:1.2rem">{{ p.usage[u[0]] }}</b><span class="muted"> / {{ limit(p.current[u[2]]) }}</span>
        </div>
      </div>
    </div>
    <div class="grid">
      <div v-for="x in p.plans" :key="x.code" class="card stack" :style="x.code === p.current.code ? 'outline:2px solid var(--accent)' : ''">
        <strong>{{ x.name }}</strong>
        <span style="font-size:1.3rem;font-weight:800">{{ Number(x.price) ? `${money(x.price)} / ${x.duration_days} j` : 'Gratuit' }}</span>
        <span class="small">{{ x.max_daily_menus }} menu{{ x.max_daily_menus > 1 ? 's' : '' }} en ligne à la fois ({{ x.max_menus }} au total)</span>
        <span class="small">{{ x.max_menu_entries }} plats par menu · {{ x.max_items }} plats au catalogue</span>
        <span class="small">{{ x.max_staff }} membres d'équipe</span>
        <span class="small">{{ x.max_followers ? `${x.max_followers.toLocaleString('fr-FR')} abonnés au plus` : 'Abonnés illimités' }}</span>
        <span class="small">Visibilité : {{ ['standard', 'renforcée', 'haute', 'maximale'][x.rank] || 'maximale' }}</span>
        <span v-if="x.code === p.current.code" class="tag ok">Package actuel</span>
        <button v-else-if="Number(x.price) && p.can_subscribe && !p.granted" class="btn small" :disabled="busy" @click="subscribe(x)">Choisir {{ x.name }}</button>
      </div>
    </div>
    <p v-if="!p.can_subscribe" class="small muted">Seul le propriétaire peut changer le package.</p>
    <template v-if="p.history.length">
      <h2>Historique</h2>
      <div class="table-wrap"><table><thead><tr><th>Package</th><th>Prix</th><th>État</th><th>Du</th><th>Au</th></tr></thead>
        <tbody><tr v-for="h in p.history" :key="h.id"><td>{{ name(h.plan_code) }}<span v-if="h.granted" class="tag ok" style="margin-left:.4rem">accordé</span></td>
          <td>{{ money(h.price) }}</td><td>{{ ST[h.status] || h.status }}</td><td>{{ when(h.start_at) }}</td><td>{{ when(h.end_at) }}</td></tr></tbody></table></div>
    </template>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { api, money, when } from '../api'
import { toast } from '../store'

const props = defineProps({ establishmentId: { type: String, required: true } })
const USAGE = [['items', 'Plats', 'max_items'], ['live_menus', 'Menus en ligne', 'max_daily_menus'], ['menus', 'Menus', 'max_menus'], ['staff', 'Équipe', 'max_staff']]
const ST = { pending: 'En attente de paiement', active: 'Actif', expired: 'Terminé', cancelled: 'Annulé', revoked: 'Retiré' }
const p = ref(null), busy = ref(false)
const limit = (v) => (v >= 100000 ? '∞' : v)
const name = (code) => p.value.plans.find((x) => x.code === code)?.name || (code === p.value.current.code ? p.value.current.name : code)
onMounted(async () => { try { p.value = await api(`/pro/establishments/${props.establishmentId}/plan`) } catch (e) { toast(e.message, 'bad') } })
async function subscribe(x) {
  busy.value = true
  try { window.location.href = (await api(`/pro/establishments/${props.establishmentId}/subscribe`, { method: 'POST', body: { plan_code: x.code } })).payment_url }
  catch (e) { toast(e.message, 'bad') } finally { busy.value = false }
}
</script>
