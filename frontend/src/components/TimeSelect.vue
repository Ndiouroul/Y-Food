<template>
  <!-- Heure au format 24 h (Sénégal) : 00 à 23 h, minutes de 5 en 5 ; jamais d'AM/PM, quelle que soit la langue du navigateur. -->
  <div class="time-select">
    <select :value="h" aria-label="Heure" @change="set($event.target.value, m || '00')">
      <option value="">--</option>
      <option v-for="x in HOURS" :key="x" :value="x">{{ x }} h</option>
    </select>
    <span>:</span>
    <select :value="m" aria-label="Minutes" :disabled="!h" @change="set(h, $event.target.value)">
      <option v-for="x in MINUTES" :key="x" :value="x">{{ x }}</option>
    </select>
    <button v-if="h && clearable" type="button" class="icon-btn small" title="Effacer" @click="$emit('update:modelValue', '')">✕</button>
  </div>
</template>
<script setup>
import { computed } from 'vue'
const props = defineProps({ modelValue: { type: String, default: '' }, clearable: { type: Boolean, default: true } })
const emit = defineEmits(['update:modelValue'])
const HOURS = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'))
const MINUTES = Array.from({ length: 12 }, (_, i) => String(i * 5).padStart(2, '0'))
const h = computed(() => (props.modelValue || '').slice(0, 2))
const m = computed(() => {
  const v = (props.modelValue || '').slice(3, 5)
  return MINUTES.includes(v) ? v : (v ? String(Math.floor(Number(v) / 5) * 5).padStart(2, '0') : '')
})
function set(hh, mm) { emit('update:modelValue', hh ? `${hh}:${mm || '00'}` : '') }
</script>
<style scoped>
.time-select { display: flex; align-items: center; gap: .3rem; }
.time-select select { width: auto; min-width: 74px; }
.time-select .small { font-size: .9rem; }
</style>
