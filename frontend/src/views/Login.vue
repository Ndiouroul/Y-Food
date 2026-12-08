<template>
  <div class="landing">
    <div class="card stack" style="max-width:420px;width:100%">
      <template v-if="mode === 'login'">
        <h1>Connexion</h1>
        <p class="muted small" style="margin-top:-.6rem">Avec votre pseudo et votre mot de passe.</p>
        <div>
          <label>Pseudo</label><input v-model="identifier" autocomplete="username" autofocus />
          <label>Mot de passe</label><input v-model="password" type="password" autocomplete="current-password" @keyup.enter="login" />
          <div class="right small" style="margin-top:.4rem"><router-link to="/mot-de-passe-oublie">Mot de passe oublié ?</router-link></div>
          <button class="btn block" style="margin-top:.8rem" :disabled="busy" @click="login">Se connecter</button>
        </div>
        <template v-if="store.config.google_client_id">
          <p class="center small muted">ou</p>
          <GoogleButton @credential="google" />
        </template>
        <p class="center small" style="margin:0">Pas encore de compte ? <a href="#" @click.prevent="mode = 'signup'; error = ''">Créer un compte</a></p>
      </template>

      <template v-else>
        <h1>Créer un compte</h1>
        <p class="muted small" style="margin-top:-.6rem">Choisissez un pseudo ; un lien d'activation part à votre adresse e-mail pour choisir votre mot de passe.</p>
        <div>
          <label>Pseudo</label><input v-model="su.pseudo" autocomplete="username" placeholder="3 à 30 caractères" />
          <label>Adresse e-mail</label><input v-model="su.email" type="email" autocomplete="email" placeholder="prenom@gmail.com" @keyup.enter="signup" />
          <button class="btn block" style="margin-top:.8rem" :disabled="busy" @click="signup">Recevoir mon lien d'activation</button>
        </div>
        <p v-if="signupInfo" class="alert" :class="signupInfo.ok ? 'ok' : 'warn'">{{ signupInfo.text }}</p>
        <p class="center small" style="margin:0">Déjà inscrit ? <a href="#" @click.prevent="mode = 'login'; error = ''">Se connecter</a></p>
      </template>
      <p v-if="error" class="alert bad">{{ error }}</p>
    </div>
  </div>
</template>
<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { signedIn, store } from '../store'
import GoogleButton from '../components/GoogleButton.vue'

const route = useRoute(), router = useRouter()
const mode = ref(route.query.inscription ? 'signup' : 'login')
const identifier = ref(''), password = ref(''), error = ref(''), busy = ref(false)
const su = ref({ email: '', pseudo: '' }), signupInfo = ref(null)
async function signup() {
  busy.value = true; error.value = ''; signupInfo.value = null
  try {
    const r = await api('/auth/signup', { method: 'POST', body: su.value })
    signupInfo.value = r.sent
      ? { ok: true, text: `${r.resent ? 'Un nouveau lien' : 'Un lien'} d'activation vient d'être envoyé à ${r.email}. Ouvrez-le pour terminer votre inscription (pensez aux courriers indésirables).` }
      : { ok: false, text: `Compte enregistré, mais le lien n'a pas pu être envoyé à ${r.email} : ${r.failure}.` }
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
function done(data) {
  signedIn(data)
  router.replace(route.query.next || (data.created ? '/parametres/profil' : '/tableau-de-bord'))
}
async function google(credential) {
  error.value = ''
  try { done(await api('/auth/google', { method: 'POST', body: { credential } })) } catch (e) { error.value = e.message }
}
async function login() {
  busy.value = true; error.value = ''
  try { done(await api('/auth/login', { method: 'POST', body: { identifier: identifier.value, password: password.value } })) } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>
