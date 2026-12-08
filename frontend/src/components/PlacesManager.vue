<template>
  <!-- Mes lieux de livraison : la position se prend sur place, une fois ; on peut ensuite se faire livrer là-bas sans y être. -->
  <div class="stack">
    <div v-for="p in places" :key="p.id" class="row place">
      <span class="pin">📍</span>
      <div style="flex:1;min-width:0"><strong>{{ p.label }}</strong><div v-if="p.landmark" class="small muted">{{ p.landmark }}</div></div>
      <button class="btn ghost small" :disabled="busy" @click="refresh(p)">Mettre à jour la position</button>
      <button class="btn ghost small" :disabled="busy" @click="remove(p)">Supprimer</button>
    </div>
    <p v-if="!places.length" class="small muted">Aucun lieu enregistré.</p>
    <div class="card stack" style="background:#fafbfd">
      <strong>Ajouter un lieu</strong>
      <p class="small muted" style="margin:0">Faites-le en étant sur place (à la maison, au travail…) : la position actuelle est enregistrée sous ce nom.</p>
      <div class="chips" style="padding:0;margin:0">
        <button v-for="s in SUGGESTED" :key="s" type="button" :class="{ on: label === s }" @click="label = s">{{ s }}</button>
      </div>
      <input v-model="label" placeholder="Nom du lieu (ex. Chez moi, Travail, Chez maman)" maxlength="40" />
      <input v-model="landmark" placeholder="Repère pour le livreur (facultatif) : portail bleu, 2e étage…" maxlength="200" />
      <MapPicker v-model="pos" />
      <button class="btn" :disabled="busy || !pos.lat" @click="add">Enregistrer ce lieu</button>
    </div>
    <p v-if="error" class="alert bad">{{ error }}</p>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { toast } from '../store'
import { deletePlace, loadPlaces, places, savePlace } from '../composables/places'
import MapPicker from './MapPicker.vue'

const SUGGESTED = ['Chez moi', 'Travail', 'Chez mes parents', 'École']
const label = ref(''), landmark = ref(''), pos = ref({}), busy = ref(false), error = ref('')
onMounted(() => loadPlaces().catch(() => {}))
async function run(fn, msg) {
  busy.value = true; error.value = ''
  try { await fn(); if (msg) toast(msg) } catch (e) { error.value = e.message } finally { busy.value = false }
}
const add = () => run(async () => {
  await savePlace({ label: label.value, landmark: landmark.value, lat: pos.value.lat, lng: pos.value.lng, accuracy: pos.value.accuracy })
  label.value = ''; landmark.value = ''; pos.value = {}
}, 'Lieu enregistré')
const remove = (p) => run(() => deletePlace(p.id), `« ${p.label} » supprimé`)
function refresh(p) {
  if (!navigator.geolocation) { error.value = 'Ce navigateur ne donne pas la position.'; return }
  busy.value = true; error.value = ''
  navigator.geolocation.getCurrentPosition(async (g) => {
    try {
      await savePlace({ label: p.label, lat: +g.coords.latitude.toFixed(6), lng: +g.coords.longitude.toFixed(6), accuracy: Math.round(g.coords.accuracy) }, p.id)
      toast(`Position de « ${p.label} » mise à jour`)
    } catch (e) { error.value = e.message } finally { busy.value = false }
  }, () => { busy.value = false; error.value = 'Localisation refusée ou introuvable : autorisez-la puis réessayez.' }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 })
}
</script>
<style scoped>
.place { background: #fff; border: 1px solid var(--line); border-radius: 14px; padding: .6rem .8rem; }
.pin { font-size: 1.3rem; }
</style>
