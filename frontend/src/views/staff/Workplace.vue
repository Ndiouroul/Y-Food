<template><p class="muted">Ouverture de votre poste…</p></template>
<script setup>
// Lien d'une notification (« commande à valider », « vous rejoignez l'équipe ») : ouvre le premier poste autorisé.
import { useRoute, useRouter } from 'vue-router'
import { store } from '../../store'

const ORDER = [['orders.check', 'caisse'], ['kitchen.prepare', 'cuisine'], ['service.serve', 'service'],
  ['pickup.handoff', 'retrait'], ['transit.supervise', 'livraison']]
const route = useRoute(), router = useRouter()
const w = (store.user?.workplaces || []).find((x) => x.id === route.params.id)
const board = w && ORDER.find(([p]) => w.owner || w.permissions.includes(p))
router.replace(board ? `/pro/postes/${w.id}/${board[1]}` : (w?.owner ? `/pro/etablissements/${w.id}` : '/catalogue'))
</script>
