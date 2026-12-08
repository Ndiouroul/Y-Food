<template>
  <div class="modal-back" @click.self="$emit('close')">
    <div class="modal" role="dialog" aria-modal="true">
      <div class="row"><h2 style="margin:0">{{ title }}</h2><div class="spacer" /><button class="icon-btn" aria-label="Fermer" @click="$emit('close')">✕</button></div>
      <slot />
    </div>
  </div>
</template>
<script setup>
defineProps({ title: { type: String, default: '' } })
defineEmits(['close'])
</script>
