<template>
  <div>
    <h1>Packages des établissements</h1>
    <p class="small muted">Réservé au compte administrateur. Vous pouvez accorder n'importe quel package, y compris
      <b>Privilège</b> (caché, au-dessus de tous les autres en tout point), et le retirer.</p>
    <div class="row"><input v-model="q" placeholder="Rechercher un établissement…" style="flex:1" @keyup.enter="load" />
      <button class="btn ghost small" @click="load">Rechercher</button></div>
    <div class="table-wrap" style="margin-top:1rem"><table>
      <thead><tr><th>Établissement</th><th>Votes</th><th>Package</th><th>Accorder</th></tr></thead>
      <tbody>
        <tr v-if="!items.length"><td colspan="4" class="muted">Aucun établissement.</td></tr>
        <tr v-for="e in items" :key="e.id">
          <td><b>{{ e.name }}</b><div class="small muted">{{ e.structure }} · {{ e.state === 'published' ? 'en ligne' : 'hors ligne' }}</div></td>
          <td><Stars :stars="e.stars" :votes="e.votes" show-count /></td>
          <td>{{ e.plan.name }}<span v-if="e.granted" class="tag ok" style="margin-left:.4rem">accordé</span>
            <div v-if="e.ends_at" class="small muted">jusqu'au {{ when(e.ends_at) }}</div></td>
          <td>
            <div class="row small">
              <select v-model="form(e).plan_code" style="width:140px">
                <option v-for="p in plans" :key="p.code" :value="p.code">{{ p.name }}{{ p.hidden ? ' (caché)' : '' }}</option></select>
              <input v-model.number="form(e).days" type="number" min="1" style="width:80px" title="Durée en jours" />
              <input v-model="form(e).note" placeholder="Note" style="width:140px" />
              <button class="btn small" @click="grant(e)">Accorder</button>
              <button v-if="e.granted" class="btn danger small" @click="revoke(e)">Retirer</button>
            </div>
          </td>
        </tr>
      </tbody></table></div>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { api, when } from '../../api'
import { toast } from '../../store'
import Stars from '../../components/Stars.vue'

const q = ref(''), items = ref([]), plans = ref([]), forms = reactive({})
const form = (e) => (forms[e.id] ||= { plan_code: 'privilege', days: 365, note: '' })
async function load() {
  try {
    const r = await api(`/admin/establishments?q=${encodeURIComponent(q.value)}`)
    items.value = r.items; plans.value = r.plans
  } catch (e) { toast(e.message, 'bad') }
}
async function grant(e) {
  try { await api(`/admin/establishments/${e.id}/grant`, { method: 'POST', body: form(e) }); toast(`Package accordé à ${e.name}`); await load() }
  catch (err) { toast(err.message, 'bad') }
}
async function revoke(e) {
  if (!confirm(`Retirer le package accordé à ${e.name} ?`)) return
  try { await api(`/admin/establishments/${e.id}/grant`, { method: 'DELETE', body: { note: form(e).note } }); toast('Package retiré'); await load() }
  catch (err) { toast(err.message, 'bad') }
}
onMounted(load)
</script>
