<template>
  <div class="landing">
    <div class="card stack" style="max-width:420px;width:100%">
      <h1>Nouveau mot de passe</h1>
      <div>
        <label>Nouveau mot de passe</label><input v-model="f.password" type="password" autocomplete="new-password" />
        <label>Confirmer le mot de passe</label><input v-model="f.password2" type="password" autocomplete="new-password" @keyup.enter="save" />
        <button class="btn block" style="margin-top:.8rem" :disabled="busy" @click="save">Enregistrer et me connecter</button>
      </div>
      <p v-if="error" class="alert bad">{{ error }} <router-link v-if="expired" to="/mot-de-passe-oublie">Demander un nouveau lien</router-link></p>
    </div>
  </div>
</template>
<script setup>
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { signedIn, toast } from '../store'

const route = useRoute(), router = useRouter()
const f = reactive({ password: '', password2: '' }), busy = ref(false), error = ref('')
const expired = computed(() => /lien|expir|invalide/i.test(error.value))
async function save() {
  busy.value = true; error.value = ''
  try {
    signedIn(await api(`/auth/password/reset/${route.params.token}`, { method: 'POST', body: f }))
    toast('Mot de passe changé. Vous êtes connecté.')
    router.replace('/tableau-de-bord')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>
