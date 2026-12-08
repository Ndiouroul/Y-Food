<template>
  <div>
    <template v-if="!props.establishmentId">
      <div class="row"><h1 style="margin:0">Comptabilité</h1><div class="spacer" />
        <select v-model="estId" style="max-width:260px" @change="load"><option v-for="e in ests" :key="e.id" :value="e.id">{{ e.name }}</option></select></div>
      <p class="small muted">Chaque établissement a sa propre comptabilité : ventes, achats, dépenses et package lui sont imputés.</p>
    </template>
    <div class="tabs"><button :class="{ on: tab === 'overview' }" @click="tab = 'overview'">Vue d'ensemble</button>
      <button :class="{ on: tab === 'purchases' }" @click="tab = 'purchases'">Achats</button>
      <button :class="{ on: tab === 'expenses' }" @click="tab = 'expenses'">Dépenses</button></div>

    <template v-if="tab === 'overview' && acc">
      <div class="grid">
        <div class="card"><div class="small muted">Ventes</div><b style="font-size:1.4rem">{{ money(acc.dashboard.sales_revenue) }}</b></div>
        <div class="card"><div class="small muted">Achats</div><b style="font-size:1.4rem">{{ money(acc.dashboard.purchases) }}</b></div>
        <div class="card"><div class="small muted">Résultat</div><b style="font-size:1.4rem">{{ money(acc.dashboard.net_result) }}</b></div>
        <div class="card"><div class="small muted">À recevoir de Y-Food</div><b style="font-size:1.4rem">{{ money(acc.balance) }}</b></div>
      </div>
      <h2>Reversements</h2>
      <div class="table-wrap"><table><thead><tr><th>Référence</th><th>Ventes</th><th>Commission</th><th>Reçu</th><th>État</th><th>Date</th></tr></thead>
        <tbody><tr v-if="!acc.payouts.length"><td colspan="6" class="muted">Aucun reversement pour le moment.</td></tr>
          <tr v-for="p in acc.payouts" :key="p.reference"><td>{{ p.reference }}</td><td>{{ money(p.gross) }}</td><td>{{ money(p.commission) }}</td>
            <td><b>{{ money(p.amount) }}</b></td><td><span class="tag" :class="p.status === 'paid' ? 'ok' : 'warn'">{{ PS[p.status] || p.status }}</span></td><td>{{ when(p.paid_at || p.created_at) }}</td></tr></tbody></table></div>
      <h2>Journal</h2>
      <div class="table-wrap"><table><thead><tr><th>Date</th><th>Libellé</th><th class="right">Montant</th></tr></thead>
        <tbody><tr v-for="j in acc.journal.entries" :key="j.seq"><td>{{ when(j.occurred_at) }}</td><td>{{ j.label }}</td><td class="right">{{ money(j.total) }}</td></tr></tbody></table></div>
    </template>

    <template v-if="tab === 'purchases' && pur">
      <div class="row"><div class="spacer" /><button class="btn" @click="newPurchase">+ Nouvel achat</button></div>
      <div v-for="p in pur.items" :key="p.id" class="card stack" style="margin-top:.8rem">
        <div class="row"><strong>{{ p.number }}</strong><span class="muted">{{ p.supplier || 'Fournisseur ?' }}</span><div class="spacer" />
          <span class="tag" :class="p.status === 'received' ? 'ok' : 'warn'">{{ p.status }}</span><b>{{ money(p.total) }}</b></div>
        <template v-if="p.status === 'draft'">
          <div class="row">
            <select v-model="p._supplier" style="flex:1"><option value="">Fournisseur…</option><option v-for="s in pur.suppliers" :key="s.id" :value="s.id">{{ s.name }}</option></select>
            <button class="btn ghost small" @click="pAction(p, 'supplier', { supplier_id: p._supplier })">Choisir</button>
          </div>
          <div class="row small">
            <select v-model="line.ingredient_id" style="flex:2"><option value="">Ingrédient…</option><option v-for="i in pur.ingredients" :key="i.id" :value="i.id">{{ i.name }}</option></select>
            <input v-model="line.pack_count" placeholder="Qté" style="width:70px" />
            <input v-model="line.price_per_unit" placeholder="Prix unitaire" style="width:110px" />
            <button class="btn ghost small" @click="pAction(p, 'line', { ...line, purchase_unit: 'unit', qty_per_unit: 1 })">Ajouter la ligne</button>
          </div>
          <div v-for="(l, i) in p.lines" :key="i" class="row small"><span style="flex:1">{{ l.name || l.ingredient_name }} × {{ l.pack_count || l.quantity }}</span><span>{{ money(l.total) }}</span></div>
          <div class="row"><button class="btn small ok" @click="pAction(p, 'receive', { paid: '1', method: 'cash' })">Réceptionner (payé)</button>
            <button class="btn small ghost" @click="pAction(p, 'receive', { paid: '', method: '' })">Réceptionner (à payer)</button>
            <button class="btn small danger" @click="pAction(p, 'cancel', {})">Annuler</button></div>
        </template>
      </div>
      <h2>Fournisseurs</h2>
      <div class="row"><input v-model="sup.name" placeholder="Nom" style="flex:1" /><input v-model="sup.phone" placeholder="Téléphone" style="flex:1" /><button class="btn ghost" @click="addSupplier">Ajouter</button></div>
    </template>

    <template v-if="tab === 'expenses' && pur">
      <div class="card stack">
        <div class="row">
          <input v-model="exp.label" placeholder="Libellé (ex. gaz, électricité)" style="flex:2" />
          <input v-model="exp.amount" type="number" placeholder="Montant" style="flex:1" />
          <select v-model="exp.category" style="flex:1"><option v-for="(l, k) in pur.expense_categories" :key="k" :value="k">{{ l }}</option></select>
          <select v-model="exp.method" style="flex:1"><option v-for="(l, k) in pur.pay_methods" :key="k" :value="k">{{ l }}</option></select>
        </div>
        <button class="btn" @click="addExpense">Enregistrer la dépense</button>
      </div>
      <div class="table-wrap" style="margin-top:1rem"><table><thead><tr><th>Date</th><th>Libellé</th><th>Catégorie</th><th class="right">Montant</th></tr></thead>
        <tbody><tr v-for="x in pur.expenses" :key="x.id"><td>{{ when(x.created_at) }}</td><td>{{ x.label }}</td><td>{{ pur.expense_categories[x.category] || x.category }}</td><td class="right">{{ money(x.amount) }}</td></tr></tbody></table></div>
    </template>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { api, money, when } from '../../api'
import { store, toast } from '../../store'

const PS = { pending: 'En cours', processing: 'En cours', paid: 'Reçu', failed: 'Échec', on_hold: 'Numéro de reversement manquant' }
const props = defineProps({ establishmentId: { type: String, default: '' } })
const ests = ref((store.user?.workplaces || []).filter((w) => w.owner || w.permissions.includes('reports.view')))
const estId = ref(props.establishmentId || ests.value[0]?.id || ''), tab = ref('overview'), acc = ref(null), pur = ref(null)
const line = reactive({ ingredient_id: '', pack_count: '', price_per_unit: '' })
const sup = reactive({ name: '', phone: '' }), exp = reactive({ label: '', amount: '', category: '', method: 'cash' })
async function load() {
  if (!estId.value) return
  try { acc.value = await api(`/pro/establishments/${estId.value}/accounting`) } catch (e) { toast(e.message, 'bad') }
  try {
    pur.value = await api(`/pro/establishments/${estId.value}/purchases`)
    exp.category ||= Object.keys(pur.value.expense_categories)[0]
  } catch { pur.value = null }
}
const run = async (fn, msg) => { try { await fn(); if (msg) toast(msg); await load() } catch (e) { toast(e.message, 'bad') } }
const newPurchase = () => run(() => api(`/pro/establishments/${estId.value}/purchases`, { method: 'POST', body: {} }))
const pAction = (p, a, body) => run(() => api(`/pro/establishments/${estId.value}/purchases/${p.id}/${a}`, { method: 'POST', body }))
const addSupplier = () => run(() => api(`/pro/establishments/${estId.value}/suppliers`, { method: 'POST', body: { ...sup, active: true } }), 'Fournisseur ajouté')
const addExpense = () => run(() => api(`/pro/establishments/${estId.value}/expenses`, { method: 'POST', body: exp }), 'Dépense enregistrée')
onMounted(load)
</script>
