<template><div ref="el" class="center" /></template>
<script setup>
// Connexion Google (Google Identity Services) : la fenêtre de choix du compte s'ouvre ; le jeton d'identité est
// envoyé à yfood-api, qui le vérifie auprès de Google et renvoie le jeton d'accès Y-Food.
import { onMounted, ref } from 'vue'
import { store } from '../store'

const emit = defineEmits(['credential'])
const el = ref(null)

function load() {
  return new Promise((resolve, reject) => {
    if (window.google?.accounts?.id) return resolve()
    const s = document.createElement('script')
    s.src = 'https://accounts.google.com/gsi/client'
    s.async = true
    s.onload = resolve
    s.onerror = reject
    document.head.appendChild(s)
  })
}
onMounted(async () => {
  if (!store.config.google_client_id) return
  try {
    await load()
    window.google.accounts.id.initialize({ client_id: store.config.google_client_id,
      callback: (r) => emit('credential', r.credential), ux_mode: 'popup' })
    window.google.accounts.id.renderButton(el.value, { theme: 'outline', size: 'large', shape: 'pill',
      text: 'continue_with', locale: 'fr', width: 300 })
  } catch { /* Google injoignable : la connexion par identifiant reste possible */ }
})
</script>
