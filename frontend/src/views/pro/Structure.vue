<template>
  <div style="max-width:680px">
    <h1>Structure</h1>
    <div v-for="s in structures" :key="s.id" class="card stack" style="margin-bottom:1rem">
      <div class="row">
        <img v-if="s.logo_url" :src="s.logo_url" alt="" style="width:56px;height:56px;border-radius:12px;object-fit:cover" />
        <strong style="flex:1">{{ s.name }}</strong>
        <span class="tag" :class="VS[s.validation_status]?.[1]">{{ VS[s.validation_status]?.[0] }}</span>
      </div>
      <div v-if="s.validation_status === 'rejected'" class="alert bad"><b>À corriger :</b>
        <ul style="margin:.3rem 0 0"><li v-for="r in (s.verdict?.reasons || ['la fiche ne correspond pas au site.'])" :key="r">{{ r }}</li></ul>
        <div v-if="!s.logo_url || !s.cover_url" class="small">Une image refusée est supprimée : envoyez-en une autre.</div></div>
      <div v-if="s.cover_url" class="cover-prev" :style="`background-image:url('${s.cover_url}')`" />
      <label>Nom de la structure</label><input v-model="s.name" />
      <label>Adresse</label><input v-model="s.address" />
      <label>Position</label><MapPicker :model-value="{ lat: s.lat, lng: s.lng }" @update:model-value="(p) => { s.lat = p.lat; s.lng = p.lng }" />
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Téléphone</label><input v-model="s.phone" inputmode="tel" /></div>
        <div style="flex:1;min-width:160px"><label>Email</label><input v-model="s.email" type="email" /></div>
      </div>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>NINEA <span class="muted">(facultatif)</span></label><input v-model="s.ninea" /></div>
        <div style="flex:1;min-width:160px"><label>Registre de commerce <span class="muted">(facultatif)</span></label><input v-model="s.legal_id" /></div>
      </div>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Logo</label><input type="file" accept="image/*" @change="image(s, 'logo', $event)" /></div>
        <div style="flex:1;min-width:160px"><label>Photo de couverture</label><input type="file" accept="image/*" @change="image(s, 'cover', $event)" /></div>
      </div>
      <button class="btn" @click="save(s)">Enregistrer</button>
      <p class="small muted" style="margin:0">Les packages et la comptabilité se gèrent dans chaque établissement
        (<router-link to="/pro/etablissements">Mes établissements</router-link> → Package / Comptabilité).</p>
    </div>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { toast } from '../../store'
import { pollWhile } from '../../composables/poll'
import MapPicker from '../../components/MapPicker.vue'

const VS = { pending: ['Validation en cours', 'warn'], accepted: ['Validée', 'ok'], rejected: ['À corriger', 'bad'], review: ['En vérification', 'warn'] }
const structures = ref([])
onMounted(async () => { structures.value = (await api('/pro')).structures })
// Statut de validation mis à jour sans toucher aux champs en cours de saisie.
pollWhile(() => structures.value.some((s) => ['pending', 'review'].includes(s.validation_status)), async () => {
  const fresh = Object.fromEntries((await api('/pro')).structures.map((x) => [x.id, x]))
  for (const s of structures.value) {
    const f = fresh[s.id]
    if (!f || f.validation_status === s.validation_status) continue
    Object.assign(s, { validation_status: f.validation_status, verdict: f.verdict, logo_url: f.logo_url, cover_url: f.cover_url })
    if (f.validation_status === 'accepted') toast(`Structure « ${s.name} » validée.`)
    else if (f.validation_status === 'rejected') toast(`Structure « ${s.name} » refusée : ${(f.verdict?.reasons || []).join(' ')}`, 'bad')
  }
}, 5000)
async function save(s) {
  try {
    const r = await api(`/pro/structures/${s.id}`, { method: 'PATCH', body: { name: s.name, address: s.address, phone: s.phone,
      email: s.email, ninea: s.ninea, legal_id: s.legal_id, ...(s.lat ? { lat: s.lat, lng: s.lng } : {}) } })
    Object.assign(s, r); toast('Structure enregistrée : nouvelle validation en cours')
  } catch (e) { toast(e.message, 'bad') }
}
async function image(s, kind, e) {
  try { Object.assign(s, await api(`/pro/structures/${s.id}/${kind}`, { method: 'POST', files: { file: e.target.files[0] } })); toast(kind === 'logo' ? 'Logo envoyé' : 'Couverture envoyée') } catch (err) { toast(err.message, 'bad') }
}
</script>

<style scoped>
.cover-prev { height: 120px; border-radius: 14px; background: var(--navy) center/cover; }
</style>
