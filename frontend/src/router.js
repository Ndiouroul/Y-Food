import { createRouter, createWebHistory } from 'vue-router'
import { store } from './store'

const routes = [
  { path: '/', name: 'landing', component: () => import('./views/Landing.vue') },
  { path: '/tableau-de-bord', name: 'dashboard', component: () => import('./views/Dashboard.vue'), meta: { auth: true } },
  { path: '/catalogue', name: 'catalog', component: () => import('./views/Catalog.vue') },
  { path: '/scanner', name: 'scan', component: () => import('./views/Scan.vue') },
  { path: '/r/:slug', name: 'restaurant', component: () => import('./views/Restaurant.vue') },
  { path: '/plat/:id', name: 'dish', component: () => import('./views/DishDetail.vue') },
  { path: '/panier', name: 'cart', component: () => import('./views/Cart.vue') },
  { path: '/commandes', name: 'my-orders', component: () => import('./views/MyOrders.vue'), meta: { auth: true } },
  { path: '/commandes/:number', name: 'tracking', component: () => import('./views/Tracking.vue') },
  { path: '/paiement/simulation/:token', name: 'pay-sim', component: () => import('./views/PaymentSimulation.vue') },
  { path: '/activation/:token', name: 'activation', component: () => import('./views/Activation.vue') },
  { path: '/connexion', name: 'login', component: () => import('./views/Login.vue') },
  { path: '/mot-de-passe-oublie', name: 'forgot', component: () => import('./views/ForgotPassword.vue') },
  { path: '/mot-de-passe/reinitialiser/:token', name: 'reset', component: () => import('./views/ResetPassword.vue') },
  { path: '/notifications', name: 'notifications', component: () => import('./views/Notifications.vue'), meta: { auth: true } },
  { path: '/parametres/profil', name: 'profile', component: () => import('./views/Profile.vue'), meta: { auth: true } },
  { path: '/devenir-revendeur', name: 'become-seller', component: () => import('./views/pro/BecomeSeller.vue'), meta: { auth: true } },
  { path: '/pro/structure', name: 'structure', component: () => import('./views/pro/Structure.vue'), meta: { auth: true } },
  { path: '/pro/etablissements', name: 'establishments', component: () => import('./views/pro/Establishments.vue'), meta: { auth: true } },
  { path: '/pro/etablissements/:id', name: 'establishment', component: () => import('./views/pro/EstablishmentEdit.vue'), meta: { auth: true } },
  { path: '/pro/personnel', name: 'staff', component: () => import('./views/pro/Staff.vue'), meta: { auth: true } },
  { path: '/pro/comptabilite', name: 'accounting', component: () => import('./views/pro/Accounting.vue'), meta: { auth: true } },
  { path: '/pro/postes/:id', name: 'workplace', component: () => import('./views/staff/Workplace.vue'), meta: { auth: true } },
  { path: '/pro/postes/:id/:board', name: 'board', component: () => import('./views/staff/Board.vue'), meta: { auth: true } },
  { path: '/admin/a-trancher', name: 'to-decide', component: () => import('./views/admin/ToDecide.vue'), meta: { auth: true } },
  { path: '/admin/packages', name: 'admin-packages', component: () => import('./views/admin/Packages.vue'), meta: { auth: true } },
  { path: '/:pathMatch(.*)*', redirect: '/catalogue' },
]

const router = createRouter({ history: createWebHistory(), routes, scrollBehavior: () => ({ top: 0 }) })

router.beforeEach((to) => {
  if (to.meta.auth && store.ready && !store.user) return { name: 'login', query: { next: to.fullPath } }
  return true
})

export default router
