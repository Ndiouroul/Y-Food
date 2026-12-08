// Lieux de livraison enregistrés (« Chez moi », « Travail »…) : dans le compte si la personne est connectée,
// sinon dans ce navigateur (visiteur sans compte).
import { ref } from 'vue'
import { api } from '../api'
import { store } from '../store'

const KEY = 'yf_places'
export const places = ref([])
const local = () => JSON.parse(localStorage.getItem(KEY) || '[]')
const keep = (list) => localStorage.setItem(KEY, JSON.stringify(list))

export async function loadPlaces() {
  places.value = store.user ? (await api('/me/places')).items : local()
  return places.value
}

export async function savePlace(data, id = null) {
  const label = (data.label || '').trim()
  if (label.length < 2) throw new Error('Donnez un nom à ce lieu (ex. Chez moi, Travail).')
  if (store.user) {
    await api(id ? `/me/places/${id}` : '/me/places', { method: id ? 'PATCH' : 'POST', body: data })
  } else {
    if (!data.lat && !id) throw new Error('Position manquante : touchez « Utiliser ma position actuelle » sur place.')
    const list = local()
    if (list.some((p) => p.label.toLowerCase() === label.toLowerCase() && p.id !== id)) throw new Error(`Vous avez déjà un lieu « ${label} ».`)
    if (id) Object.assign(list.find((p) => p.id === id) || {}, data, { label })
    else list.push({ id: `loc_${Date.now()}`, ...data, label })
    keep(list)
  }
  return loadPlaces()
}

export async function deletePlace(id) {
  if (store.user) await api(`/me/places/${id}`, { method: 'DELETE' })
  else keep(local().filter((p) => p.id !== id))
  return loadPlaces()
}
