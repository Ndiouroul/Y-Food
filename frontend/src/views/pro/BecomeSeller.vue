<template>
  <div style="max-width:680px">
    <h1>Devenir revendeur</h1>
    <ol class="small muted"><li :style="step1 ? 'color:var(--ok)' : ''">Compléter votre profil</li><li>Créer votre structure</li><li>Ajouter vos restaurants, vos plats et votre personnel</li></ol>
    <div v-if="!step1" class="card stack">
      <p>Avant de créer votre boutique, complétez votre profil : {{ store.user.profile_issues.join(', ') }}.</p>
      <router-link to="/parametres/profil" class="btn">Compléter mon profil</router-link>
    </div>
    <div v-else class="card stack">
      <h2 style="margin-top:0">Votre structure</h2>
      <p class="small muted">L'identité de votre entreprise. Le type d'activité (restaurant, fast-food, bar…) se choisit
        ensuite pour chaque établissement : une structure peut en avoir plusieurs, dans des domaines différents.</p>
      <label>Nom de la structure</label><input v-model="f.name" placeholder="Ex. Groupe Awa" />
      <label>Adresse</label><input v-model="f.address" placeholder="Quartier, rue, ville" />
      <label>Position</label><MapPicker v-model="pos" />
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Téléphone</label><input v-model="f.phone" inputmode="tel" placeholder="77 000 00 00" /></div>
        <div style="flex:1;min-width:160px"><label>Email</label><input v-model="f.email" type="email" placeholder="contact@…" /></div>
      </div>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>NINEA <span class="muted">(facultatif)</span></label><input v-model="f.ninea" /></div>
        <div style="flex:1;min-width:160px"><label>Registre de commerce <span class="muted">(facultatif)</span></label><input v-model="f.legal_id" placeholder="SN-DKR-…" /></div>
      </div>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Logo</label><input type="file" accept="image/*" @change="logo = $event.target.files[0]" /></div>
        <div style="flex:1;min-width:160px"><label>Photo de couverture</label><input type="file" accept="image/*" @change="cover = $event.target.files[0]" /></div>
      </div>
      <p v-if="error" class="alert bad">{{ error }}</p>
      <button class="btn" :disabled="busy" @click="create">Créer ma structure</button>
      <p class="small muted">La structure est vérifiée automatiquement ; vous êtes averti dès qu'elle est validée.</p>
    </div>
  </div>
</template>
<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api'
import { store, toast } from '../../store'
import MapPicker from '../../components/MapPicker.vue'

const router = useRouter()
const step1 = computed(() => !store.user.profile_issues.length)
const f = reactive({ name: '', address: '', phone: '', email: '', ninea: '', legal_id: '' })
const pos = ref({}), logo = ref(null), cover = ref(null), busy = ref(false), error = ref('')
async function create() {
  busy.value = true; error.value = ''
  try {
    const acc = await api('/pro/structures', { method: 'POST', body: { ...f, ...(pos.value.lat ? { lat: pos.value.lat, lng: pos.value.lng } : {}) } })
    if (logo.value) await api(`/pro/structures/${acc.id}/logo`, { method: 'POST', files: { file: logo.value } })
    if (cover.value) await api(`/pro/structures/${acc.id}/cover`, { method: 'POST', files: { file: cover.value } })
    store.user = await api('/me')
    toast('Structure créée')
    router.push('/pro/etablissements')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>
