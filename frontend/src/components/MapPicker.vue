<template>
  <!-- Position par le GPS du téléphone / la localisation du navigateur, sans carte à manipuler. -->
  <div class="locator">
    <button type="button" class="btn small" :disabled="busy" @click="locate">
      {{ busy ? 'Localisation…' : modelValue?.lat ? '📍 Mettre à jour avec ma position actuelle' : '📍 Utiliser ma position actuelle' }}
    </button>
    <div class="small" style="margin-top:.35rem">
      <span v-if="error" style="color:var(--bad)">{{ error }}</span>
      <span v-else-if="modelValue?.lat" style="color:var(--ok)">✓ Position enregistrée<template v-if="accuracy"> (précision ≈ {{ accuracy }} m)</template>.</span>
      <span v-else class="muted">Touchez le bouton et autorisez la localisation quand le navigateur le demande.</span>
      <div v-if="accuracy > 150" style="color:var(--warn)">Position approximative : activez le GPS (ou approchez-vous d'une fenêtre), puis touchez de nouveau le bouton.</div>
    </div>
  </div>
</template>

<script setup>
// La position (latitude, longitude) vient du navigateur ; elle sert au livreur et au calcul des frais (vol d'oiseau × 1,5).
import { onMounted, ref } from 'vue'

const props = defineProps({ modelValue: { type: Object, default: () => ({}) }, autoLocate: Boolean })
const emit = defineEmits(['update:modelValue'])
const busy = ref(false), error = ref(''), accuracy = ref(0)

function locate() {
  error.value = ''
  if (!window.isSecureContext) { error.value = 'La localisation exige une connexion sécurisée (https).'; return }
  if (!navigator.geolocation) { error.value = 'Ce navigateur ne donne pas la position.'; return }
  busy.value = true
  navigator.geolocation.getCurrentPosition((p) => {
    busy.value = false
    accuracy.value = Math.round(p.coords.accuracy || 0)
    emit('update:modelValue', { lat: +p.coords.latitude.toFixed(6), lng: +p.coords.longitude.toFixed(6), accuracy: accuracy.value })
  }, (e) => {
    busy.value = false
    error.value = e.code === 1
      ? "Localisation refusée : autorisez-la pour ce site (icône à gauche de l'adresse du site), puis touchez de nouveau le bouton."
      : 'Position introuvable pour le moment : activez le GPS et réessayez.'
  }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 })
}
onMounted(() => { if (props.autoLocate && !props.modelValue?.lat) locate() })
defineExpose({ locate })
</script>
