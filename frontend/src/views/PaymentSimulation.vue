<template>
  <div style="max-width:460px;margin:auto">
    <div class="card stack center">
      <div class="tag warn">Mode essai : aucun argent réel</div>
      <h1>Paiement</h1>
      <template v-if="info">
        <p style="font-size:1.6rem;font-weight:800">{{ money(info.amount) }}</p>
        <p class="muted small">Référence {{ info.reference }} · {{ info.purpose === 'subscription' ? 'Package' : `Commande ${info.checkout}` }}</p>
        <template v-if="info.status === 'pending'">
          <button class="btn ok block" :disabled="busy" @click="pay('success')">Simuler un paiement réussi (Wave / OM)</button>
          <button class="btn danger block" :disabled="busy" @click="pay('failure')">Simuler un échec</button>
        </template>
        <p v-else class="alert">Ce paiement est déjà {{ info.status === 'confirmed' ? 'confirmé' : 'clos' }}.</p>
        <router-link v-if="info.purpose === 'subscription'" to="/pro/structure" class="btn ghost block">Retour à ma structure</router-link>
        <router-link v-else :to="`/commandes/${info.checkout}`" class="btn ghost block">Suivre la commande</router-link>
      </template>
      <p v-if="error" class="alert bad">{{ error }}</p>
    </div>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, money } from '../api'

const route = useRoute(), router = useRouter(), info = ref(null), busy = ref(false), error = ref('')
onMounted(async () => { try { info.value = await api(`/payments/simulate/${route.params.token}`) } catch (e) { error.value = e.message } })
async function pay(outcome) {
  busy.value = true
  try {
    const r = await api(`/payments/simulate/${route.params.token}`, { method: 'POST', body: { outcome } })
    router.push(r.purpose === 'subscription' ? '/pro/structure' : `/commandes/${r.checkout}`)
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>
