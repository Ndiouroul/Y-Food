<template>
  <div v-if="r">
    <!-- Espace de l'établissement : couverture, logo, abonnement, code QR, menus et produits, avis. -->
    <div class="cover" :style="r.cover_url ? `background-image:url('${r.cover_url}')` : ''" />
    <div class="card row" style="margin:-2.5rem .8rem 1rem;position:relative;align-items:flex-start">
      <img v-if="r.logo_url" :src="r.logo_url" alt="" style="width:76px;height:76px;border-radius:16px;object-fit:cover;border:3px solid var(--card, #fff)" />
      <div style="flex:1;min-width:200px">
        <h1 style="margin:0">{{ r.name }}</h1>
        <div v-if="r.structure && r.structure !== r.name" class="small muted">{{ r.structure }}</div>
        <div class="small muted">{{ r.address }}</div>
        <div v-if="r.specialties" class="small">{{ r.specialties }}</div>
        <div class="row small" style="margin-top:.3rem">
          <span class="tag" :class="r.can_order ? 'ok' : 'warn'">{{ r.can_order ? 'Commandes ouvertes' : r.why }}</span>
          <Stars :stars="r.stars" :votes="r.votes" show-count />
          <span v-if="r.rating_count">★ {{ Number(r.rating).toFixed(1) }} ({{ r.rating_count }} avis)</span>
          <span>{{ r.followers }} abonné{{ r.followers > 1 ? 's' : '' }}</span>
          <a v-if="r.whatsapp" :href="`https://wa.me/${r.whatsapp.replace(/\D/g, '')}`" target="_blank" rel="noopener">WhatsApp</a>
          <a v-if="r.phone" :href="`tel:${r.phone}`">{{ r.phone }}</a>
        </div>
      </div>
      <div class="stack" style="align-items:flex-end">
        <button class="btn small" :class="{ ghost: r.following }" :disabled="busy" @click="follow">{{ r.following ? '✓ Abonné' : "S'abonner" }}</button>
        <button class="btn small" :class="{ ghost: !r.voted }" :disabled="busy" @click="vote">{{ r.voted ? '★ Voté' : '☆ Voter' }}</button>
        <button class="btn ghost small" @click="showQr = !showQr">Code QR</button>
      </div>
    </div>
    <div v-if="showQr" class="card center" style="margin-bottom:1rem">
      <img :src="qr" alt="Code QR de l'établissement" style="width:200px;height:200px" />
      <p class="small muted">Scannez pour ouvrir cet espace. <a :href="`${qr}?download=1`">Télécharger</a></p>
    </div>
    <p v-if="r.description" class="muted">{{ r.description }}</p>

    <template v-for="m in r.menus" :key="m.id">
      <h2>🍲 {{ m.title }}
        <span class="small muted">{{ m.available_from || m.available_until ? `${m.available_from || '00:00'} – ${m.available_until || '23:59'}` : 'toute la journée' }}</span>
        <span v-if="!m.open_now" class="tag warn" style="margin-left:.4rem">Pas servi en ce moment</span></h2>
      <p v-if="m.note" class="muted small">{{ m.note }}</p>
      <div class="grid"><DishCard v-for="d in m.items" :key="d.entry_id" :dish="d" :logo-url="r.structure_logo_url || r.logo_url" :establishment="r" @add="addToCart(d, r)" /></div>
    </template>
    <template v-for="g in r.catalog" :key="g.section">
      <h2>{{ g.section }}</h2>
      <div class="grid"><DishCard v-for="d in g.items" :key="d.id" :dish="d" :logo-url="r.structure_logo_url || r.logo_url" :establishment="r" @add="addToCart(d, r)" /></div>
    </template>
    <p v-if="!r.menus.length && !r.catalog.length" class="card muted">Rien n'est encore en ligne ici.</p>

    <h2>Avis</h2>
    <p class="small muted">Notez l'établissement depuis « Mes commandes » après avoir été servi.</p>
    <div v-if="r.ratings.length" class="stack">
      <div v-for="(a, i) in r.ratings" :key="i" class="card small"><b>{{ '★'.repeat(a.score) }}{{ '☆'.repeat(5 - a.score) }}</b>
        <span class="muted"> · {{ when(a.created_at) }}</span><div v-if="a.comment">{{ a.comment }}</div></div>
    </div>
    <p v-else class="muted small">Pas encore d'avis.</p>

    <h2>Horaires</h2>
    <div class="card small"><div v-for="(h, d) in r.hours" :key="d" class="row"><span style="width:90px">{{ DAYS[d] }}</span><span class="muted">{{ h || 'Fermé' }}</span></div></div>
  </div>
  <p v-else-if="error" class="alert bad">{{ error }}</p>
</template>
<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { API_BASE, api, when } from '../api'
import { addToCart, store, toast } from '../store'
import DishCard from '../components/DishCard.vue'
import Stars from '../components/Stars.vue'

const DAYS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
const route = useRoute(), router = useRouter(), r = ref(null), error = ref(''), busy = ref(false), showQr = ref(false)
const qr = computed(() => (r.value ? `${API_BASE}${r.value.qr_url}` : ''))
onMounted(async () => { try { r.value = await api(`/establishments/${route.params.slug}`) } catch (e) { error.value = e.message } })
async function vote() {
  if (!store.user) return router.push({ name: 'login', query: { next: route.fullPath } })
  busy.value = true
  try {
    const x = await api(`/establishments/${r.value.slug}/vote`, { method: 'POST' })
    Object.assign(r.value, x)
    toast(x.voted ? 'Merci pour votre vote !' : 'Vote retiré')
  } catch (e) { toast(e.message, 'bad') } finally { busy.value = false }
}
async function follow() {
  if (!store.user) return router.push({ name: 'login', query: { next: route.fullPath } })
  busy.value = true
  try { Object.assign(r.value, await api(`/establishments/${r.value.slug}/follow`, { method: 'POST', body: {} })) } catch (e) { toast(e.message, 'bad') } finally { busy.value = false }
}
</script>

<style scoped>
.cover { height: 200px; border-radius: 22px; background: radial-gradient(circle at 85% 10%, var(--navy-2), var(--navy) 62%) center/cover; box-shadow: var(--shadow); }
</style>
