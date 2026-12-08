<template>
  <div class="shell" :class="{ open: menuOpen, guest: !store.user }">
    <header class="topbar">
      <button class="icon-btn only-mobile" aria-label="Menu" @click="menuOpen = !menuOpen">☰</button>
      <router-link to="/" class="brand"><span class="logo">Y</span><span>Y-<b>Food</b></span></router-link>
      <!-- Barre principale, sur toutes les pages : Accueil, Tableau de bord (connecté), Catalogue, Connexion / Déconnexion. -->
      <nav class="mainnav only-desktop">
        <router-link to="/" exact-active-class="on">Accueil</router-link>
        <router-link v-if="store.user" to="/tableau-de-bord" active-class="on">Tableau de bord</router-link>
        <router-link to="/catalogue" active-class="on">Catalogue</router-link>
      </nav>
      <div class="spacer" />
      <router-link to="/scanner" class="icon-btn" aria-label="Scanner le code QR d'une boutique" title="Scanner une boutique">📷</router-link>
      <router-link to="/panier" class="icon-btn" aria-label="Panier">🛒<b v-if="cartCount" class="badge">{{ cartCount }}</b></router-link>
      <template v-if="store.user">
        <router-link to="/notifications" class="icon-btn" aria-label="Notifications">🔔<b v-if="store.unread" class="badge">{{ store.unread }}</b></router-link>
        <router-link to="/parametres/profil" class="avatar" :title="store.user.display_name">
          <img v-if="store.user.avatar_url" :src="store.user.avatar_url" alt="" />
          <span v-else>{{ initials }}</span>
        </router-link>
        <button class="btn small ghost only-desktop" @click="logout">Déconnexion</button>
      </template>
      <template v-else>
        <router-link to="/connexion?inscription=1" class="btn small ghost only-desktop">Créer un compte</router-link>
        <router-link to="/connexion" class="btn small">Connexion</router-link>
      </template>
    </header>

    <aside class="sidebar" @click="menuOpen = false">
      <nav>
        <router-link to="/" exact-active-class="router-link-active">🏠 Accueil</router-link>
        <router-link v-if="store.user" to="/tableau-de-bord">📋 Tableau de bord</router-link>
        <router-link to="/catalogue">🍽️ Catalogue</router-link>
        <router-link to="/scanner">📷 Scanner une boutique</router-link>

        <template v-if="store.user">
          <p class="nav-title">Commander</p>
          <router-link to="/panier">🛒 Panier <b v-if="cartCount" class="pill">{{ cartCount }}</b></router-link>
          <router-link to="/commandes">🧾 Mes commandes</router-link>

          <template v-if="workplaces.length">
            <p class="nav-title">Mes postes</p>
            <template v-for="w in workplaces" :key="w.id">
              <router-link v-for="b in boardsOf(w)" :key="w.id + b.key" :to="`/pro/postes/${w.id}/${b.key}`">
                {{ b.icon }} {{ b.label }} <small class="muted">· {{ w.name }}</small>
              </router-link>
            </template>
          </template>

          <p class="nav-title">Gestion</p>
          <template v-if="store.user.has_structure">
            <router-link to="/pro/structure">🏢 Structure</router-link>
            <router-link to="/pro/etablissements">🏪 Établissements</router-link>
            <router-link to="/pro/personnel">👥 Personnel</router-link>
            <router-link to="/pro/comptabilite">📊 Comptabilité</router-link>
          </template>
          <router-link v-else to="/devenir-revendeur" class="cta">✨ Devenir revendeur / créer une boutique</router-link>

          <p class="nav-title">Paramètres</p>
          <router-link to="/parametres/profil">👤 Profil</router-link>
          <router-link v-if="store.user.is_admin" to="/admin/a-trancher">⚖️ À trancher</router-link>
          <router-link v-if="store.user.is_system" to="/admin/packages">💎 Packages</router-link>
          <a href="#" @click.prevent="logout">↩ Déconnexion</a>
        </template>
        <template v-else>
          <router-link to="/connexion" exact-active-class="router-link-active">🔑 Connexion</router-link>
          <router-link to="/connexion?inscription=1">✨ Créer un compte</router-link>
        </template>
      </nav>
    </aside>

    <main class="content" :class="{ wide: $route.name === 'landing' }"><router-view :key="$route.fullPath" /></main>

    <nav class="bottom-nav only-mobile">
      <router-link to="/" exact-active-class="router-link-active">🏠<span>Accueil</span></router-link>
      <router-link to="/catalogue">🍽️<span>Catalogue</span></router-link>
      <router-link to="/scanner" class="scan-tab">📷<span>Scanner</span></router-link>
      <router-link to="/panier">🛒<span>Panier</span><b v-if="cartCount" class="badge">{{ cartCount }}</b></router-link>
      <router-link :to="store.user ? '/tableau-de-bord' : '/connexion'">{{ store.user ? '📋' : '🔑' }}<span>{{ store.user ? 'Tableau' : 'Connexion' }}</span></router-link>
      <a href="#" @click.prevent="menuOpen = !menuOpen">☰<span>Menu</span></a>
    </nav>
  </div>
  <div class="toasts"><div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.kind">{{ t.text }}</div></div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { store, cartCount, signOut } from './store'

const router = useRouter()
const menuOpen = ref(false)
const initials = computed(() => (store.user?.display_name || '?').split(' ').map((s) => s[0]).join('').slice(0, 2))
const workplaces = computed(() => store.user?.workplaces || [])

const BOARDS = [
  { key: 'caisse', perm: 'orders.check', label: 'Caisse', icon: '💳' },
  { key: 'cuisine', perm: 'kitchen.prepare', label: 'Cuisine', icon: '👩‍🍳' },
  { key: 'service', perm: 'service.serve', label: 'Service', icon: '🛎️' },
  { key: 'retrait', perm: 'pickup.handoff', label: 'Retrait', icon: '🛍️' },
  { key: 'livraison', perm: 'transit.supervise', label: 'Livraisons', icon: '🛵' },
]
const boardsOf = (w) => BOARDS.filter((b) => w.owner || w.permissions.includes(b.perm))

async function logout() {
  await signOut()
  router.push('/')
}
</script>
