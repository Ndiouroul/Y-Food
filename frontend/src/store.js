// État partagé : session (jeton, utilisateur), panier (tous restaurants confondus), notifications, messages.
import { reactive, computed } from 'vue'
import { api } from './api'

const saved = JSON.parse(localStorage.getItem('yf_cart') || '[]')

export const store = reactive({
  user: null,
  ready: false,
  cart: saved,
  unread: 0,
  config: { google_client_id: '', payment_provider: 'simulated', delivery: false },
  toasts: [],
})

export const cartCount = computed(() => store.cart.reduce((n, l) => n + Number(l.quantity || 0), 0))
export const cartRestaurants = computed(() => {
  const by = {}
  for (const l of store.cart) {
    by[l.establishment_id] ??= { id: l.establishment_id, name: l.establishment_name, lines: [] }
    by[l.establishment_id].lines.push(l)
  }
  return Object.values(by)
})

function persist() {
  localStorage.setItem('yf_cart', JSON.stringify(store.cart))
}

export function addToCart(dish, establishment, quantity = 1) {
  const key = dish.entry_id || dish.id
  const found = store.cart.find((l) => (l.entry_id || l.item_id) === key)
  if (found) found.quantity = Number(found.quantity) + quantity
  else store.cart.push({ item_id: dish.id, entry_id: dish.entry_id || null, name: dish.name, price: dish.price,
    image: dish.images?.[0] || '', quantity, establishment_id: establishment.id, establishment_name: establishment.name })
  persist()
  toast(`${dish.name} ajouté au panier`)
}

export function setQuantity(line, q) {
  line.quantity = Math.max(0, Number(q) || 0)
  store.cart = store.cart.filter((l) => l.quantity > 0)
  persist()
}

export function clearCart() {
  store.cart = []
  persist()
}

export function toast(text, kind = 'ok') {
  const t = { id: Math.random(), text, kind }
  store.toasts.push(t)
  // Les alertes restent plus longtemps pour laisser le temps de les lire.
  setTimeout(() => { store.toasts = store.toasts.filter((x) => x.id !== t.id) }, kind === 'ok' ? 3500 : 9000)
}

export async function loadMe() {
  try {
    store.config = await api('/auth/config')
  } catch { /* hors ligne */ }
  if (localStorage.getItem('yf_token')) {
    try {
      store.user = await api('/me')
      refreshUnread()
    } catch {
      store.user = null
    }
  }
  store.ready = true
}

export async function refreshUnread() {
  if (!store.user) return
  try {
    store.unread = (await api('/me/notifications')).unread
  } catch { /* silencieux */ }
}

export function signedIn(data) {
  localStorage.setItem('yf_token', data.token)
  store.user = data.user
  refreshUnread()
}

export async function signOut() {
  try { await api('/auth/logout', { method: 'POST' }) } catch { /* déjà expiré */ }
  localStorage.removeItem('yf_token')
  store.user = null
}

export const can = (perm) => (store.user?.workplaces || []).some((w) => w.owner || w.permissions.includes(perm))
