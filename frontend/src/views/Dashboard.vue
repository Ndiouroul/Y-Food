<template>
  <div>
    <div class="banner">
      <span class="eyebrow">Tableau de bord</span>
      <h1>Bonjour <span>{{ store.user.first_name || store.user.pseudo || store.user.display_name }}</span> 👋</h1>
      <p>Tout votre Y-Food au même endroit : commandes, boutiques, équipe et postes.</p>
    </div>

    <div v-if="store.user.profile_issues?.length" class="alert warn" style="margin-bottom:1rem">
      Profil à compléter : {{ store.user.profile_issues.join(', ') }}. <router-link to="/parametres/profil">Compléter</router-link>
    </div>

    <h2>Mon compte</h2>
    <div class="grid">
      <router-link to="/commandes" class="feature tile"><div class="ico">🧾</div><h3>Mes commandes</h3>
        <p>{{ checkouts === null ? '…' : checkouts ? `${checkouts} commande${checkouts > 1 ? 's' : ''}` : 'Aucune commande pour le moment' }}</p></router-link>
      <router-link to="/notifications" class="feature tile"><div class="ico">🔔</div><h3>Notifications</h3>
        <p>{{ store.unread ? `${store.unread} non lue${store.unread > 1 ? 's' : ''}` : 'Tout est lu' }}</p></router-link>
      <router-link to="/catalogue" class="feature tile"><div class="ico">🍽️</div><h3>Catalogue</h3><p>Les menus servis en ce moment.</p></router-link>
      <router-link to="/parametres/profil" class="feature tile"><div class="ico">👤</div><h3>Profil</h3><p>Pseudo, nom, téléphone, adresse, mot de passe.</p></router-link>
    </div>

    <template v-if="pro">
      <h2>Mes boutiques</h2>
      <div v-if="!pro.structures.length && !store.user.has_structure" class="cta-band" style="padding:32px 24px">
        <h2>Vous vendez à manger ?</h2>
        <p>Créez votre structure puis vos établissements : menus, plats, code QR, équipe, caisse et cuisine.</p>
        <router-link to="/devenir-revendeur" class="btn">Créer ma boutique</router-link>
      </div>
      <div v-else class="grid">
        <router-link v-for="s in pro.structures" :key="s.id" to="/pro/structure" class="feature tile">
          <div class="ico">🏢</div><h3>{{ s.name }}</h3>
          <p><span class="tag" :class="tagOf(s.validation_status)">{{ label(s.validation_status) }}</span></p>
        </router-link>
        <router-link to="/pro/etablissements" class="feature tile"><div class="ico">➕</div><h3>Établissements</h3><p>Créer, compléter, publier ; plats et menus.</p></router-link>
        <router-link to="/pro/personnel" class="feature tile"><div class="ico">👥</div><h3>Personnel</h3>
          <p>{{ pro.pending_staff ? `${pro.pending_staff} demande(s) à approuver` : 'Équipe et postes' }}</p></router-link>
        <router-link to="/pro/comptabilite" class="feature tile"><div class="ico">📊</div><h3>Comptabilité</h3><p>Ventes, reversements, livres.</p></router-link>
      </div>

      <template v-if="pro.workplaces.length">
        <h2>Mes établissements</h2>
        <div class="grid">
          <div v-for="w in pro.workplaces" :key="w.id" class="card stack">
            <div class="row"><strong style="color:var(--navy)">{{ w.name }}</strong><div class="spacer" />
              <span class="tag" :class="tagOf(w.validation_status)">{{ label(w.validation_status) }}</span></div>
            <div class="small muted">{{ w.address || 'Adresse à compléter' }}</div>
            <div v-if="w.counts && Object.keys(w.counts).length" class="row small">
              <span v-for="(n, k) in w.counts" :key="k" class="tag">{{ k }} : {{ n }}</span></div>
            <div class="row">
              <router-link v-if="w.owner" :to="`/pro/etablissements/${w.id}`" class="btn small">Gérer</router-link>
              <router-link :to="`/pro/postes/${w.id}`" class="btn small ghost">Postes</router-link>
              <router-link :to="`/r/${w.slug}`" class="btn small ghost">Voir l'espace</router-link>
            </div>
          </div>
        </div>
      </template>
    </template>

    <template v-if="store.user.is_admin">
      <h2>Plateforme</h2>
      <div class="grid"><router-link to="/admin/a-trancher" class="feature tile"><div class="ico">⚖️</div><h3>À trancher</h3><p>Validations que Y-GPU n'a pas pu décider.</p></router-link></div>
    </template>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'
import { store } from '../store'

const pro = ref(null), checkouts = ref(null)
const LABELS = { accepted: 'Validé', qualified: 'Validée', pending: 'En validation', submitted: 'En validation', rejected: 'À corriger',
  needs_changes: 'À corriger', draft: 'Brouillon', suspended: 'Suspendue', escalated: 'Examen manuel' }
const label = (v) => LABELS[v] || v || '—'
const tagOf = (v) => (['accepted', 'qualified'].includes(v) ? 'ok' : ['rejected', 'needs_changes', 'suspended'].includes(v) ? 'bad' : 'warn')
onMounted(async () => {
  try { pro.value = await api('/pro') } catch { pro.value = { structures: [], workplaces: [], pending_staff: 0 } }
  try { checkouts.value = (await api('/me/checkouts')).items.length } catch { checkouts.value = 0 }
})
</script>

<style scoped>
.tile { display: block; color: inherit; }
.tile h3 { margin-top: 0; }
</style>
