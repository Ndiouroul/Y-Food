<template>
  <div>
    <div class="row">
      <div style="flex:1;min-width:140px"><label>Région</label>
        <select v-model="v.region" @change="v.department = ''; v.commune_code = ''"><option value="">—</option>
          <option v-for="r in regions" :key="r">{{ r }}</option></select></div>
      <div style="flex:1;min-width:140px"><label>Département</label>
        <select v-model="v.department" @change="v.commune_code = ''"><option value="">—</option>
          <option v-for="d in departments" :key="d">{{ d }}</option></select></div>
      <div style="flex:1;min-width:140px"><label>Commune</label>
        <select v-model="v.commune_code"><option value="">—</option>
          <option v-for="c in communes" :key="c.code" :value="c.code">{{ c.name }}</option></select></div>
    </div>
    <label>Adresse (quartier, rue)</label>
    <input v-model="v.address" placeholder="Ex. Médina, rue 10" />
    <label>Repère</label>
    <input v-model="v.landmark" placeholder="Ex. derrière la mosquée, portail bleu" />
    <label>Position exacte</label>
    <MapPicker v-model="pos" />
    <template v-if="recipient">
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Destinataire</label><input v-model="v.recipient_name" /></div>
        <div style="flex:1;min-width:160px"><label>Téléphone du destinataire</label><input v-model="v.recipient_phone" inputmode="tel" /></div>
      </div>
      <label>Instructions pour le livreur</label>
      <input v-model="v.instructions" placeholder="Facultatif" />
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import MapPicker from './MapPicker.vue'

const props = defineProps({ modelValue: { type: Object, default: () => ({}) }, recipient: Boolean })
const emit = defineEmits(['update:modelValue'])
const v = reactive({ region: 'Dakar', department: '', commune_code: '', address: '', landmark: '', lat: null, lng: null,
  recipient_name: '', recipient_phone: '', instructions: '', ...props.modelValue })
const territory = ref({})
const regions = computed(() => Object.keys(territory.value))
const departments = computed(() => Object.keys(territory.value[v.region] || {}))
const communes = computed(() => (territory.value[v.region] || {})[v.department] || [])
const pos = computed({ get: () => ({ lat: v.lat, lng: v.lng }), set: (p) => { v.lat = p.lat; v.lng = p.lng } })
watch(v, () => emit('update:modelValue', { ...v }), { deep: true, immediate: true })
onMounted(async () => { territory.value = (await api('/referentials')).territory })
</script>
