<template>
  <div class="landing">
    <div class="card stack" style="max-width:420px;width:100%">
      <h1>Activer mon compte</h1>
      <template v-if="info">
        <p class="muted small">Compte : <b>{{ info.email }}</b>. Complétez vos informations et choisissez votre mot de passe.</p>
        <div class="row">
          <div style="flex:1"><label>Prénom</label><input v-model="f.first_name" autocomplete="given-name" /></div>
          <div style="flex:1"><label>Nom</label><input v-model="f.last_name" autocomplete="family-name" /></div>
        </div>
        <template v-if="info.pseudo_needed"><label>Nom d'utilisateur</label><input v-model="f.pseudo" autocomplete="username" /></template>
        <label>Téléphone (facultatif)</label><input v-model="f.phone" type="tel" autocomplete="tel" />
        <label>Mot de passe</label><input v-model="f.password" type="password" autocomplete="new-password" />
        <label>Confirmer le mot de passe</label><input v-model="f.password2" type="password" autocomplete="new-password" @keyup.enter="submit" />
        <button class="btn block" style="margin-top:.8rem" :disabled="busy" @click="submit">Activer mon compte</button>
      </template>
      <template v-else-if="invalid">
        <p class="alert bad">{{ error }}</p>
        <button class="btn block" :disabled="busy" @click="resend">Recevoir un nouveau lien</button>
        <p v-if="notice" class="alert">{{ notice }}</p>
      </template>
      <p v-else-if="!error" class="muted">Vérification du lien…</p>
      <p v-if="error && !invalid" class="alert bad">{{ error }}</p>
    </div>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { signedIn } from '../store'

const route = useRoute(), router = useRouter(), tok = route.params.token
const info = ref(null), invalid = ref(false), error = ref(''), notice = ref(''), busy = ref(false)
const f = reactive({ first_name: '', last_name: '', pseudo: '', phone: '', password: '', password2: '' })
onMounted(async () => {
  try {
    info.value = await api(`/auth/activation/${tok}`)
    f.first_name = info.value.first_name || ''; f.last_name = info.value.last_name || ''
  } catch (e) { invalid.value = true; error.value = e.message }
})
async function submit() {
  busy.value = true; error.value = ''
  try {
    const data = await api(`/auth/activation/${tok}`, { method: 'POST', body: f })
    signedIn(data)
    const work = data.user.workplaces?.[0]
    router.replace(route.query.pro === '1' ? '/devenir-revendeur' : work ? `/pro/postes/${work.id}` : '/tableau-de-bord')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function resend() {
  busy.value = true
  try { notice.value = (await api(`/auth/activation/${tok}/resend`, { method: 'POST', body: {} })).message } catch (e) { notice.value = e.message } finally { busy.value = false }
}
</script>
