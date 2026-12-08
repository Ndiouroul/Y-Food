<template>
  <!-- Échelle relative de 0 à 9 étoiles, par demi-étoile : le plus voté a 9 étoiles. -->
  <span class="stars" :title="`${label} sur 9 — ${votes} vote${votes > 1 ? 's' : ''}`" :aria-label="`${label} étoiles sur 9`">
    <span v-for="i in 9" :key="i" class="st" :class="value >= i ? 'full' : value >= i - 0.5 ? 'half' : ''">★</span>
    <span v-if="showCount" class="cnt">{{ votes }}</span>
  </span>
</template>
<script setup>
import { computed } from 'vue'
const props = defineProps({ stars: { type: [Number, String], default: 0 }, votes: { type: Number, default: 0 }, showCount: Boolean })
const value = computed(() => Number(props.stars) || 0)
const label = computed(() => value.value.toLocaleString('fr-FR'))
</script>
<style scoped>
.stars { display: inline-flex; align-items: center; gap: 1px; font-size: .85em; line-height: 1; white-space: nowrap; }
.st { color: #d6d6d6; position: relative; }
.st.full { color: #f5a623; }
.st.half { background: linear-gradient(90deg, #f5a623 50%, #d6d6d6 50%); -webkit-background-clip: text; background-clip: text; color: transparent; }
.cnt { margin-left: .35em; color: var(--muted, #777); font-size: .9em; }
</style>
