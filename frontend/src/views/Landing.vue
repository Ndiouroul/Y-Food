<template>
  <div class="home">
    <header class="hero"><div class="wrap">
      <span class="eyebrow">Livraison &amp; restauration</span>
      <h1>Vos plats préférés, <span>livrés simplement</span>.</h1>
      <p>Y-Food réunit les restaurants, bars, glaciers et boulangeries près de chez vous. Commandez dans plusieurs
        établissements à la fois, payez une seule fois, mangez sur place, à emporter ou faites-vous livrer.</p>
      <div class="actions">
        <button class="btn" @click="start">🍽️ Voir les plats du moment</button>
        <button class="btn outline" @click="seller">{{ store.user?.has_structure ? 'Gérer ma boutique' : 'Créer ma boutique' }}</button>
      </div>
    </div></header>

    <section><div class="wrap">
      <div class="title"><h2>Tout ce qu'il faut pour bien manger</h2><p>Une expérience fluide, du choix du plat à la livraison.</p></div>
      <div class="features">
        <article class="feature"><div class="ico">🍲</div><h3>Cuisines variées</h3><p>Sénégalaise, malienne, libanaise, chinoise, française… filtrez par cuisine, ingrédient ou établissement.</p></article>
        <article class="feature"><div class="ico">🛵</div><h3>Livraison suivie</h3><p>Une seule course pour tout votre panier, suivie en direct jusqu'à votre porte.</p></article>
        <article class="feature"><div class="ico">💳</div><h3>Paiement unique</h3><p>Wave ou Orange Money : un paiement pour plusieurs restaurants, remboursé automatiquement si besoin.</p></article>
        <article class="feature"><div class="ico">⭐</div><h3>Vos adresses d'abord</h3><p>Abonnez-vous à vos établissements préférés : leurs plats s'affichent en premier.</p></article>
      </div>
    </div></section>

    <section style="padding-top:0"><div class="wrap">
      <div class="title"><h2>Commandez en trois étapes</h2><p>Simple, rapide et transparent.</p></div>
      <div class="steps">
        <div class="step"><h3>Choisissez</h3><p>Parcourez les menus servis en ce moment et composez votre panier.</p></div>
        <div class="step"><h3>Payez une fois</h3><p>Un seul paiement, même si vos plats viennent de plusieurs établissements.</p></div>
        <div class="step"><h3>Savourez</h3><p>Sur place, à emporter ou livré : vous êtes prévenu à chaque étape.</p></div>
      </div>
    </div></section>

    <section style="padding-top:0"><div class="wrap">
      <div class="cta-band">
        <h2>Vous tenez un restaurant, un bar ou une boutique ?</h2>
        <p>Créez votre espace en quelques minutes : menus, plats, code QR, équipe, caisse et cuisine.</p>
        <button class="btn" @click="seller">Créer ma boutique gratuitement</button>
      </div>
    </div></section>

    <footer class="footer">© Y-Food — les plats du moment, près de chez vous.</footer>
  </div>
</template>
<script setup>
import { useRouter } from 'vue-router'
const router = useRouter()
import { store } from '../store'
function start() { router.push('/catalogue') }
function seller() { router.push(store.user?.has_structure ? '/pro/etablissements' : '/devenir-revendeur') }
</script>
