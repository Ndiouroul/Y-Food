<template>
  <!-- Deux destinations : le logo et le badge orange de l'établissement → page de l'établissement ;
       partout ailleurs sur la carte → fiche du plat. -->
  <div class="dish" role="link" tabindex="0" :aria-label="`Voir le plat ${dish.name}`" @click="openDish" @keyup.enter.self="openDish">
    <div class="ph" :style="dish.images?.[0] ? `background-image:url('${dish.images[0]}')` : ''">
      <span v-if="!dish.images?.[0]">🍲</span>
      <router-link v-if="logo && estLink" :to="estLink" class="brand-logo-link" :title="`Voir ${est.name}`" @click.stop="toEstablishment">
        <img :src="logo" :alt="est.name" class="brand-logo" /></router-link>
      <img v-else-if="logo" :src="logo" alt="" class="brand-logo" />
      <span class="price-badge">{{ money(dish.price) }}</span>
    </div>
    <div class="body">
      <router-link v-if="showRestaurant && estLink" :to="estLink" class="est-badge" :title="`Voir ${est.name}`" @click.stop>
        <span class="est-ico">🏪</span><span class="est-name">{{ est.name }}</span>
        <Stars v-if="est.votes" :stars="est.stars" :votes="est.votes" class="est-stars" />
      </router-link>
      <strong class="name">{{ dish.name }}</strong>
      <p v-if="dish.description" class="clamp small muted">{{ dish.description }}</p>
      <div class="spacer" />
      <p v-if="!dish.orderable" class="small why">{{ dish.why }}</p>
      <button v-else class="btn block small" @click.stop="$emit('add', dish)">＋ Ajouter au panier</button>
    </div>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { money } from '../api'
import Stars from './Stars.vue'
const props = defineProps({ dish: { type: Object, required: true }, showRestaurant: Boolean, logoUrl: { type: String, default: '' },
  establishment: { type: Object, default: null } })
defineEmits(['add'])
const router = useRouter(), route = useRoute()
// L'établissement vient du plat (catalogue) ou de la page qui l'affiche (page de l'établissement).
const est = computed(() => props.dish.establishment || props.establishment || {})
const estLink = computed(() => (est.value.slug ? `/r/${est.value.slug}` : ''))
// Déjà sur la page de l'établissement : on remonte en haut de sa page.
const toEstablishment = () => { if (route.path === estLink.value) window.scrollTo({ top: 0, behavior: 'smooth' }) }
const openDish = () => router.push(`/plat/${props.dish.id}`)
const logo = computed(() => props.logoUrl || props.dish.establishment?.structure_logo_url || props.dish.establishment?.logo_url || '')
</script>
<style scoped>
.dish { cursor: pointer; }
.brand-logo-link { position: absolute; left: .6rem; top: .6rem; border-radius: 12px; transition: transform .15s; }
.brand-logo-link:hover { transform: scale(1.08); }
.brand-logo-link .brand-logo { position: static; display: block; }
.est-badge { align-self: flex-start; max-width: 100%; display: inline-flex; align-items: center; gap: .35rem;
  background: var(--brand); color: #fff; border-radius: 99px; padding: .22rem .7rem .22rem .5rem; font-size: .78rem; font-weight: 700;
  box-shadow: 0 2px 6px rgba(249, 115, 22, .3); transition: background .15s; }
.est-badge:hover { background: var(--brand-dark); color: #fff; }
.est-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.est-ico { font-size: .9em; }
.est-stars { background: #fff; border-radius: 99px; padding: 1px 5px; font-size: .7rem; }
.brand-logo { position: absolute; left: .6rem; top: .6rem; width: 42px; height: 42px; border-radius: 12px; object-fit: cover;
  background: #fff; border: 2px solid #fff; box-shadow: var(--shadow); }
.clamp { margin: 0; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; text-overflow: ellipsis; }
.why { color: var(--warn); margin: 0; font-weight: 600; }
.name { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
</style>
