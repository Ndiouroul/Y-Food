<template>
  <div style="max-width:640px">
    <h1>Profil</h1>
    <p v-if="store.user.profile_issues.length" class="alert">À compléter : {{ store.user.profile_issues.join(', ') }}.</p>
    <div class="card stack">
      <div class="row">
        <div class="avatar" style="width:72px;height:72px;font-size:1.5rem"><img v-if="store.user.avatar_url" :src="store.user.avatar_url" alt="" /><span v-else>📷</span></div>
        <label class="btn ghost small" style="margin:0">Changer la photo<input type="file" accept="image/*" capture="user" hidden @change="avatar" /></label>
      </div>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Prénom</label><input v-model="f.first_name" /></div>
        <div style="flex:1;min-width:160px"><label>Nom</label><input v-model="f.last_name" /></div>
      </div>
      <label>Email</label><input :value="store.user.email" disabled />
      <label>Téléphone</label><input v-model="f.phone" inputmode="tel" />
      <label class="check"><input v-model="f.whatsapp_opt_in" type="checkbox" /> Recevoir les notifications importantes sur WhatsApp</label>
      <label>Présentation</label><textarea v-model="f.bio" placeholder="Quelques mots sur vous" />
      <label>Adresse</label><input v-model="f.address" />
      <label>Position</label><MapPicker v-model="pos" />
      <p v-if="error" class="alert bad">{{ error }}</p>
      <button class="btn" :disabled="busy" @click="save">Enregistrer</button>
    </div>
    <h2>Mes lieux de livraison</h2>
    <p class="small muted" style="margin-top:-.4rem">Enregistrez « Chez moi », « Travail »… pour commander et vous faire livrer là-bas, même quand vous n'y êtes pas.</p>
    <PlacesManager />
  </div>
</template>
<script setup>
import { computed, reactive, ref } from 'vue'
import { api } from '../api'
import { store, toast } from '../store'
import MapPicker from '../components/MapPicker.vue'
import PlacesManager from '../components/PlacesManager.vue'

const u = store.user
const f = reactive({ first_name: u.first_name, last_name: u.last_name, phone: u.phone, whatsapp_opt_in: u.whatsapp_opt_in,
  bio: u.bio, address: u.address, lat: u.lat, lng: u.lng })
const pos = computed({ get: () => ({ lat: f.lat, lng: f.lng }), set: (p) => { f.lat = p.lat; f.lng = p.lng } })
const busy = ref(false), error = ref('')
async function save() {
  busy.value = true; error.value = ''
  try { store.user = await api('/me', { method: 'PATCH', body: f }); toast('Profil enregistré') } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function avatar(e) {
  const file = e.target.files[0]
  if (!file) return
  try { store.user = await api('/me/avatar', { method: 'POST', files: { file } }); toast('Photo mise à jour') } catch (err) { toast(err.message, 'bad') }
}
</script>
