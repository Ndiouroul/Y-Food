<template>
  <div>
    <div class="row"><h1 style="margin:0">Personnel</h1><div class="spacer" /><button class="btn" :disabled="!ests.length" @click="open = true">+ Ajouter personnel</button></div>
    <div v-if="pending.length" class="alert" style="margin:1rem 0">
      <b>{{ pending.length }} personne(s) ajoutée(s) par un gérant attendent votre accord.</b>
      <div v-for="m in pending" :key="m.id" class="row" style="margin-top:.4rem">
        <span style="flex:1">{{ m.email }} — {{ m.roles.join(', ') }} · {{ m.establishment }}</span>
        <button class="btn ok small" @click="approve(m, true)">Approuver</button>
        <button class="btn danger small" @click="approve(m, false)">Refuser</button>
      </div>
    </div>
    <div class="table-wrap" style="margin-top:1rem"><table>
      <thead><tr><th>Rôle</th><th>Nom</th><th>Téléphone</th><th>Restaurant</th><th>État</th><th></th></tr></thead>
      <tbody>
        <tr v-if="!members.length"><td colspan="6" class="muted">Aucun membre pour le moment.</td></tr>
        <tr v-for="m in members" :key="m.id">
          <td>{{ m.roles.join(', ') }}</td><td>{{ m.name }}<div class="small muted">{{ m.email }}</div></td><td>{{ m.phone }}</td>
          <td>{{ m.establishment }}</td><td><span class="tag" :class="ST[m.status]?.[1]">{{ ST[m.status]?.[0] || m.status }}</span></td>
          <td class="right">
            <button v-if="m.status === 'active'" class="btn ghost small" @click="setStatus(m, 'disabled')">Désactiver</button>
            <button v-else-if="m.status === 'disabled'" class="btn ghost small" @click="setStatus(m, 'active')">Réactiver</button>
          </td>
        </tr>
      </tbody>
    </table></div>
    <Modal v-if="open" title="Ajouter personnel" @close="open = false">
      <label>Restaurant</label>
      <select v-model="f.establishment_id"><option v-for="e in ests" :key="e.id" :value="e.id">{{ e.name }}</option></select>
      <label>Rôle</label>
      <select v-model="f.role"><option v-for="(l, k) in ROLES" :key="k" :value="k">{{ l }}</option></select>
      <label>Email de la personne</label><input v-model="f.email" type="email" placeholder="prenom@gmail.com" />
      <p class="small muted">Elle reçoit un lien d'inscription par email (connexion Google possible) et est rattachée à ce restaurant.
        Ajoutée par un gérant, elle reste inactive jusqu'à l'accord du propriétaire.</p>
      <p v-if="error" class="alert bad">{{ error }}</p>
      <button class="btn block" :disabled="busy" @click="invite">Envoyer l'invitation</button>
    </Modal>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { api } from '../../api'
import { toast } from '../../store'
import Modal from '../../components/Modal.vue'

const ROLES = { manager: 'Gérant', cashier: 'Caissier', cook: 'Cuisinier', server: 'Serveur', pickup: 'Responsable de retrait', delivery: 'Responsable de livraison' }
const ST = { active: ['Actif', 'ok'], pending_approval: ['En attente du propriétaire', 'warn'], disabled: ['Désactivé', 'bad'] }
const members = ref([]), ests = ref([]), open = ref(false), busy = ref(false), error = ref('')
const f = reactive({ establishment_id: '', role: 'cashier', email: '' })
const pending = computed(() => members.value.filter((m) => m.status === 'pending_approval'))
async function load() {
  const r = await api('/pro/team')
  members.value = r.members
  ests.value = r.establishments
  if (!f.establishment_id && ests.value[0]) f.establishment_id = ests.value[0].id
}
async function invite() {
  busy.value = true; error.value = ''
  try {
    const r = await api('/pro/team', { method: 'POST', body: f })
    if (!r.email_sent) {
      toast(r.email_reason === 'not_configured'
        ? `Membre ajouté, mais l'e-mail n'est pas parti : l'envoi d'e-mails n'est pas encore configuré. Prévenez ${f.email} vous-même.`
        : `Membre ajouté, mais l'e-mail d'invitation à ${f.email} n'a pas pu partir. Prévenez la personne vous-même.`, 'warn')
    } else if (!r.new_account) {
      toast(`${f.email} a déjà un compte Y-Food : la personne est avisée dans l'application${r.status === 'active' ? '' : ' (en attente du propriétaire)'}`)
    } else toast(r.status === 'active' ? 'Invitation envoyée' : 'Invitation envoyée : en attente du propriétaire')
    open.value = false; f.email = ''
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function approve(m, ok) {
  try { await api(`/pro/team/${m.id}/approve`, { method: 'POST', body: { approved: ok } }); await load() } catch (e) { toast(e.message, 'bad') }
}
async function setStatus(m, status) {
  try { await api(`/pro/team/${m.id}/status`, { method: 'POST', body: { status } }); await load() } catch (e) { toast(e.message, 'bad') }
}
onMounted(load)
</script>
