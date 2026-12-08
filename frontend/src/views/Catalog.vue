<template>
  <div>
    <div class="banner">
      <span class="eyebrow">Catalogue</span>
      <h1>Qu'est-ce qu'on <span>mange</span> aujourd'hui ?</h1>
      <p>Tous les plats des menus publiés : touchez un plat pour tout voir. Ceux des établissements que vous suivez passent en premier.</p>
      <div class="searchbar">
        <input v-model="q" placeholder="🔎 Plat, ingrédient, cuisine ou établissement" @keyup.enter="load" />
        <select v-model="cuisine" @change="load"><option value="">Toutes les cuisines</option>
          <option v-for="(l, k) in cuisines" :key="k" :value="k">{{ l }}</option></select>
        <button class="btn" @click="load">Rechercher</button>
      </div>
    </div>
    <div v-if="Object.keys(cuisines).length" class="chips">
      <button :class="{ on: !cuisine }" @click="pick('')">Tout</button>
      <button v-for="(l, k) in cuisines" :key="k" :class="{ on: cuisine === k }" @click="pick(k)">{{ l }}</button>
    </div>
    <div class="tabs">
      <button :class="{ on: tab === 'dishes' }" @click="tab = 'dishes'">Plats</button>
      <button :class="{ on: tab === 'restaurants' }" @click="tab = 'restaurants'">Établissements</button>
    </div>
    <p v-if="loading" class="empty"><span class="big">🍳</span><br />Chargement…</p>
    <p v-else-if="error" class="alert bad">{{ error }}</p>
    <template v-else-if="tab === 'dishes'">
      <div v-if="!dishes.length" class="empty"><div class="big">🍽️</div>Rien à commander pour cette recherche en ce moment.<br /><span class="small">Essayez une autre cuisine, ou regardez les établissements.</span></div>
      <div class="grid"><DishCard v-for="d in dishes" :key="d.id" :dish="d" show-restaurant @add="addToCart(d, d.establishment)" /></div>
      <!-- Chargement par 20 : arrivé au bas de la liste, les 20 suivants sont demandés. -->
      <div ref="sentinel" class="feed-end">
        <span v-if="more" class="small muted">{{ loadingMore ? 'Chargement des plats suivants…' : '' }}</span>
        <span v-else-if="dishes.length > 20" class="small muted">Vous avez tout vu ({{ dishes.length }} plats).</span>
      </div>
    </template>
    <div v-else class="grid">
      <router-link v-for="r in restaurants" :key="r.id" :to="`/r/${r.slug}`" class="dish" style="color:inherit">
        <div class="ph" :style="r.cover_url || r.logo_url ? `background-image:url('${r.cover_url || r.logo_url}')` : ''"><span v-if="!r.cover_url && !r.logo_url">🏪</span></div>
        <div class="body">
          <strong>{{ r.name }}</strong>
          <span class="small muted">{{ r.address }}</span>
          <span class="row small"><span class="tag" :class="r.can_order ? 'ok' : 'warn'">{{ r.can_order ? 'Ouvert' : r.why }}</span>
            <Stars v-if="r.votes" :stars="r.stars" :votes="r.votes" />
            <span v-if="r.rating_count">★ {{ Number(r.rating).toFixed(1) }}</span>
            <span v-if="r.modes.delivery">🛵</span><span v-if="r.modes.pickup">🛍️</span><span v-if="r.modes.dine_in">🍽️</span></span>
        </div>
      </router-link>
    </div>
  </div>
</template>
<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import { addToCart } from '../store'
import DishCard from '../components/DishCard.vue'
import Stars from '../components/Stars.vue'

const q = ref(''), cuisine = ref(''), cuisines = ref({}), tab = ref('dishes'), dishes = ref([]), restaurants = ref([]), loading = ref(true), error = ref('')
const sentinel = ref(null), next = ref(null), more = ref(false), loadingMore = ref(false)
let observer = null, generation = 0
function pick(k) { cuisine.value = k; load() }
const feedUrl = (offset) => `/catalog?${new URLSearchParams({ q: q.value, cuisine: cuisine.value, offset }).toString()}`
async function load() {
  const gen = ++generation
  loading.value = true
  error.value = ''
  try {
    const qs = q.value ? `?q=${encodeURIComponent(q.value)}` : ''
    const [feed, list] = await Promise.all([api(feedUrl(0)), api(`/establishments${qs}`)])
    if (gen !== generation) return
    dishes.value = feed.dishes
    next.value = feed.next_offset
    more.value = feed.next_offset != null
    restaurants.value = list.items
  } catch (e) { error.value = e.message } finally { if (gen === generation) loading.value = false }
  await nextTick()
  watchEnd()
}
async function loadMore() {
  if (!more.value || loadingMore.value || loading.value) return
  const gen = generation
  loadingMore.value = true
  try {
    const feed = await api(feedUrl(next.value))
    if (gen !== generation) return
    const have = new Set(dishes.value.map((d) => d.id))
    dishes.value.push(...feed.dishes.filter((d) => !have.has(d.id)))
    next.value = feed.next_offset
    more.value = feed.next_offset != null
  } catch (e) { more.value = false; error.value = e.message } finally { loadingMore.value = false }
  await nextTick()
  watchEnd()
}
// Observe le bas de la liste ; si la page n'est pas encore pleine, enchaîne directement.
function watchEnd() {
  if (!sentinel.value) return
  observer ||= new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) loadMore() }, { rootMargin: '400px' })
  observer.disconnect()
  observer.observe(sentinel.value)
}
watch(tab, async () => { await nextTick(); watchEnd() })
onBeforeUnmount(() => observer?.disconnect())
onMounted(async () => {
  load()
  try { cuisines.value = (await api('/referentials')).cuisines || {} } catch { /* filtre facultatif */ }
})
</script>

<style scoped>
.feed-end { min-height: 40px; display: grid; place-items: center; padding: 1rem 0; }
</style>
