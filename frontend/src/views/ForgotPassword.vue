<template>
  <div class="landing">
    <div class="card stack" style="max-width:420px;width:100%">
      <h1>Mot de passe oublié</h1>
      <p class="muted small" style="margin-top:-.6rem">Saisissez l'adresse e-mail de votre compte : vous recevrez un lien pour choisir un nouveau mot de passe.</p>
      <div>
        <label>Adresse e-mail</label><input v-model="email" type="email" autocomplete="email" placeholder="prenom@gmail.com" @keyup.enter="send" />
        <button class="btn block" style="margin-top:.8rem" :disabled="busy" @click="send">Recevoir le lien</button>
      </div>
      <p v-if="info" class="alert" :class="info.ok ? 'ok' : 'warn'">{{ info.text }}</p>
      <p v-if="error" class="alert bad">{{ error }}</p>
      <p class="center small" style="margin:0"><router-link to="/connexion">← Retour à la connexion</router-link></p>
    </div>
  </div>
</template>
<script setup>
import { ref } from 'vue'
import { api } from '../api'

const email = ref(''), busy = ref(false), info = ref(null), error = ref('')
async function send() {
  busy.value = true; error.value = ''; info.value = null
  try {
    const r = await api('/auth/password/forgot', { method: 'POST', body: { email: email.value } })
    info.value = r.sent
      ? { ok: true, text: `Lien envoyé à ${email.value}. Ouvrez-le pour choisir un nouveau mot de passe (pensez aux courriers indésirables).` }
      : { ok: false, text: `Le lien n'a pas pu être envoyé : ${r.failure}. Réessayez plus tard.` }
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>
