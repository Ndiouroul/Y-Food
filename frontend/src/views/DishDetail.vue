<template>
  <div v-if="d" class="dd">
    <router-link to="/catalogue" class="small">← Catalogue</router-link>
    <div class="dd-grid">
      <div>
        <div class="dd-photo" :style="photo ? `background-image:url('${photo}')` : ''">
          <span v-if="!photo">🍲</span>
          <router-link v-if="logo" :to="`/r/${d.establishment.slug}`" class="dd-logo-link" :title="`Voir ${d.establishment.name}`">
            <img :src="logo" :alt="d.establishment.name" class="dd-logo" /></router-link>
        </div>
        <div v-if="d.images.length > 1" class="row" style="margin-top:.5rem">
          <button v-for="(img, i) in d.images" :key="img" class="thumb" :class="{ on: i === current }" :style="`background-image:url('${img}')`" @click="current = i" />
        </div>
      </div>

      <div class="card stack">
        <div>
          <h1 style="margin:0">{{ d.name }}</h1>
          <router-link :to="`/r/${d.establishment.slug}`" class="small">{{ d.establishment.name }}</router-link>
        </div>
        <div class="row">
          <span class="price">{{ money(d.price) }}</span><span v-if="d.unit_label" class="muted small">/ {{ d.unit_label }}</span>
        </div>
        <div class="row">
          <span class="tag" :class="d.halal === false ? 'warn' : 'ok'">{{ d.halal === false ? 'Non halal' : 'Halal' }}</span>
          <span v-if="d.cuisine_label" class="tag">Cuisine {{ d.cuisine_label.toLowerCase() }}</span>
          <span v-if="d.category_label" class="tag brand">{{ d.category_label }}</span>
        </div>
        <div v-if="d.description"><h3 class="lbl">Description</h3><p style="margin:0;white-space:pre-line">{{ d.description }}</p></div>
        <div v-if="d.ingredients"><h3 class="lbl">Ingrédients</h3><p style="margin:0;white-space:pre-line">{{ d.ingredients }}</p></div>
        <div v-if="d.menus.length"><h3 class="lbl">Servi dans</h3>
          <div v-for="m in d.menus" :key="m.entry_id" class="row small">
            <span>🍽️ {{ m.title }}</span>
            <span class="muted">{{ m.available_from || m.available_until ? `${m.available_from || '00:00'} – ${m.available_until || '23:59'}` : 'toute la journée' }}</span>
            <span class="tag" :class="m.open_now ? 'ok' : 'warn'">{{ m.open_now ? 'Servi maintenant' : 'Pas en ce moment' }}</span>
          </div>
        </div>
        <div class="row small muted">
          <span v-if="d.establishment.modes.delivery">🛵 Livraison</span><span v-if="d.establishment.modes.pickup">🛍️ À emporter</span><span v-if="d.establishment.modes.dine_in">🍽️ Sur place</span>
        </div>
        <p v-if="!d.orderable" class="alert warn" style="margin:0">{{ d.why }}</p>
        <div v-else class="row">
          <span class="qty"><button @click="qty = Math.max(1, qty - 1)">−</button><span>{{ qty }}</span><button @click="qty++">+</button></span>
          <button class="btn" style="flex:1" @click="add">＋ Ajouter au panier · {{ money(Number(d.price) * qty) }}</button>
        </div>
      </div>
    </div>
  </div>
  <p v-else-if="error" class="alert bad">{{ error }}</p>
  <p v-else class="empty"><span class="big">🍳</span><br />Chargement…</p>
</template>
<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, money } from '../api'
import { addToCart } from '../store'

const route = useRoute(), d = ref(null), error = ref(''), qty = ref(1), current = ref(0)
const photo = computed(() => d.value?.images?.[current.value] || '')
const logo = computed(() => d.value?.establishment?.structure_logo_url || d.value?.establishment?.logo_url || '')
onMounted(async () => { try { d.value = await api(`/dishes/${route.params.id}`) } catch (e) { error.value = e.message } })
function add() { addToCart(d.value, d.value.establishment, qty.value) }
</script>
<style scoped>
.dd-grid { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: 1.4rem; margin-top: .8rem; align-items: start; }
@media (max-width: 860px) { .dd-grid { grid-template-columns: 1fr; } }
.dd-photo { aspect-ratio: 4/3; border-radius: 22px; background: linear-gradient(135deg, var(--brand-soft), #ffe4cc) center/cover no-repeat;
  position: relative; display: grid; place-items: center; font-size: 4rem; box-shadow: var(--shadow); }
.dd-logo-link { position: absolute; left: 1rem; top: 1rem; border-radius: 16px; transition: transform .15s; }
.dd-logo-link:hover { transform: scale(1.06); }
.dd-logo-link .dd-logo { position: static; display: block; }
.dd-logo { position: absolute; left: 1rem; top: 1rem; width: 64px; height: 64px; border-radius: 16px; object-fit: cover; background: #fff; border: 3px solid #fff; box-shadow: var(--shadow); }
.thumb { width: 64px; height: 48px; border-radius: 10px; border: 2px solid transparent; background: #eee center/cover; cursor: pointer; }
.thumb.on { border-color: var(--brand); }
.price { font-size: 1.6rem; font-weight: 800; color: var(--brand-dark); }
.lbl { font-size: .78rem; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 0 0 .25rem; }
</style>
