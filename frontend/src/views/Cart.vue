<template>
  <div>
    <h1>Panier</h1>
    <p v-if="!store.cart.length" class="muted">Votre panier est vide. <router-link to="/catalogue">Voir les plats du jour</router-link></p>
    <template v-else>
      <div v-for="g in cartRestaurants" :key="g.id" class="card" style="margin-bottom:.8rem">
        <strong>{{ g.name }}</strong>
        <div v-for="l in g.lines" :key="l.entry_id || l.item_id" class="row" style="margin-top:.5rem">
          <span style="flex:1">{{ l.name }} <span class="muted small">{{ money(l.price) }}</span></span>
          <span class="qty"><button @click="setQuantity(l, l.quantity - 1); quote = null">−</button><span>{{ l.quantity }}</span>
            <button @click="setQuantity(l, Number(l.quantity) + 1); quote = null">+</button></span>
        </div>
      </div>

      <div class="card stack">
        <div>
          <label>Comment voulez-vous votre commande ?</label>
          <div class="row">
            <label class="check"><input v-model="mode" type="radio" value="delivery" @change="quote = null" /> 🛵 Livraison</label>
            <label class="check"><input v-model="mode" type="radio" value="pickup" :disabled="multi" @change="quote = null" /> 🛍️ À emporter</label>
            <label class="check"><input v-model="mode" type="radio" value="dine_in" :disabled="multi" @change="quote = null" /> 🍽️ Sur place</label>
          </div>
          <p v-if="multi" class="small muted">Plusieurs restaurants : une seule livraison, un seul paiement. Le livreur passe chez chacun.</p>
        </div>
        <div class="row">
          <div style="flex:1;min-width:180px"><label>Votre nom</label><input v-model="contact.name" autocomplete="name" @input="quote = null" /></div>
          <div style="flex:1;min-width:180px"><label>Votre téléphone</label><input v-model="contact.phone" inputmode="tel" autocomplete="tel" placeholder="77 000 00 00" @input="quote = null" /></div>
        </div>
        <template v-if="mode === 'delivery'">
          <label>Livrer où ?</label>
          <div class="stack" style="margin-top:0">
            <label v-for="p in places" :key="p.id" class="check where" :class="{ on: where === p.id }">
              <input v-model="where" type="radio" :value="p.id" @change="quote = null" />
              <span>📍 <b>{{ p.label }}</b><span v-if="p.landmark" class="small muted"> · {{ p.landmark }}</span></span></label>
            <label class="check where" :class="{ on: where === 'here' }">
              <input v-model="where" type="radio" value="here" @change="quote = null" /> <span>🧭 <b>Ma position actuelle</b></span></label>
          </div>
          <template v-if="where === 'here'">
            <label class="check consent"><input v-model="consent" type="checkbox" @change="quote = null" />
              J'accepte d'être localisé pour la livraison (ma position sert au livreur et au calcul des frais).</label>
            <template v-if="consent">
              <MapPicker v-model="pos" auto-locate @update:model-value="quote = null" />
              <div v-if="pos.lat" class="row" style="align-items:flex-end">
                <div style="flex:1;min-width:180px"><label>Enregistrer ce lieu pour plus tard <span class="muted">(facultatif)</span></label>
                  <input v-model="newLabel" placeholder="Ex. Chez moi, Travail" maxlength="40" /></div>
                <button class="btn ghost small" :disabled="!newLabel.trim()" @click="keepHere">Enregistrer</button>
              </div>
            </template>
          </template>
          <label>Repère pour le livreur <span class="muted">(facultatif)</span></label>
          <input v-model="landmark" placeholder="Ex. derrière la mosquée, portail bleu" @input="quote = null" />
        </template>
        <div v-if="mode === 'dine_in'"><label>Table</label><input v-model="table" placeholder="Ex. T4" /></div>
        <p v-if="error" class="alert bad">{{ error }}</p>
        <button v-if="!quote" class="btn block" :disabled="busy" @click="getQuote">Calculer le total</button>
      </div>

      <div v-if="quote" class="card stack" style="margin-top:1rem">
        <h2 style="margin:0">Récapitulatif</h2>
        <div v-for="r in quote.restaurants" :key="r.establishment_id" class="row"><span style="flex:1">{{ r.name }}</span><b>{{ money(r.subtotal) }}</b></div>
        <div class="row"><span style="flex:1">Frais de service</span><span>{{ money(quote.service_fee) }}</span></div>
        <div v-if="mode === 'delivery'" class="row"><span style="flex:1">Livraison
          <span class="muted small">({{ quote.route.stops }} arrêt(s){{ quote.route.distance_km ? `, ≈ ${quote.route.distance_km} km` : '' }}{{ quote.route.duration_min ? `, ≈ ${quote.route.duration_min} min` : '' }})</span></span>
          <span>{{ money(quote.delivery_fee) }}</span></div>
        <div class="row" style="font-size:1.2rem"><b style="flex:1">Total</b><b>{{ money(quote.total) }}</b></div>
        <p class="small muted">Vous pouvez annuler tant que la caisse du restaurant n'a pas validé votre commande.</p>
        <button class="btn block" :disabled="busy" @click="place">Payer {{ money(quote.total) }}</button>
        <button class="btn ghost block" @click="quote = null">Modifier</button>
      </div>
    </template>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, money, newKey } from '../api'
import { store, cartRestaurants, setQuantity, clearCart, toast } from '../store'
import MapPicker from '../components/MapPicker.vue'
import { loadPlaces, places, savePlace } from '../composables/places'

const router = useRouter()
const mode = ref('delivery'), table = ref(''), quote = ref(null), busy = ref(false), error = ref('')
const pos = ref({}), consent = ref(false), landmark = ref(''), where = ref('here'), newLabel = ref('')
const chosen = computed(() => places.value.find((p) => p.id === where.value))
const contact = reactive({ name: store.user?.display_name || '', phone: store.user?.phone || '' })
const multi = computed(() => cartRestaurants.value.length > 1)
let idem = newKey('chk')
onMounted(async () => {
  try { await loadPlaces(); if (places.value.length) where.value = places.value[0].id } catch { /* lieux facultatifs */ }
})
async function keepHere() {
  try {
    await savePlace({ label: newLabel.value, lat: pos.value.lat, lng: pos.value.lng, accuracy: pos.value.accuracy, landmark: landmark.value })
    toast(`« ${newLabel.value.trim()} » enregistré`)
    where.value = places.value.find((p) => p.label.toLowerCase() === newLabel.value.trim().toLowerCase())?.id || 'here'
    newLabel.value = ''
  } catch (e) { error.value = e.message }
}

function body() {
  return { mode: mode.value, table_label: table.value, contact,
    lines: store.cart.map((l) => ({ item_id: l.item_id, ...(l.entry_id ? { entry_id: l.entry_id } : {}), quantity: String(l.quantity) })),
    delivery: mode.value !== 'delivery' ? undefined : chosen.value
      ? { ...(store.user ? { place_id: chosen.value.id } : { lat: chosen.value.lat, lng: chosen.value.lng, accuracy: chosen.value.accuracy, place_label: chosen.value.label }),
          location_consent: true, landmark: landmark.value || chosen.value.landmark || '', recipient_name: contact.name, recipient_phone: contact.phone }
      : { lat: pos.value.lat, lng: pos.value.lng, accuracy: pos.value.accuracy, location_consent: consent.value, landmark: landmark.value,
          recipient_name: contact.name, recipient_phone: contact.phone } }
}
async function getQuote() {
  error.value = ''
  if (mode.value === 'delivery' && !chosen.value && !consent.value) { error.value = "Cochez « J'accepte d'être localisé » pour être livré, ou choisissez à emporter / sur place."; return }
  if (mode.value === 'delivery' && !chosen.value && !pos.value.lat) { error.value = 'Position manquante : touchez « Utiliser ma position actuelle ».'; return }
  busy.value = true
  try { quote.value = await api('/checkout/quote', { method: 'POST', body: body() }) } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function place() {
  busy.value = true; error.value = ''
  try {
    const r = await api('/checkout', { method: 'POST', body: { ...body(), quote: quote.value }, headers: { 'Idempotency-Key': idem } })
    if (r.tracking_token) localStorage.setItem(`yf_track_${r.number}`, r.tracking_token)
    clearCart()
    idem = newKey('chk')
    const url = new URL(r.payment_url, location.origin)
    if (url.origin === location.origin) router.push(url.pathname + url.search)
    else location.href = r.payment_url
  } catch (e) { error.value = e.message; quote.value = null } finally { busy.value = false }
}
</script>
