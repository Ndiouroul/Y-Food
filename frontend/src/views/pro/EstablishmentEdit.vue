<template>
  <div v-if="e">
    <div class="row"><h1 style="margin:0">{{ e.name }}</h1><div class="spacer" />
      <span class="tag" :class="e.state === 'published' ? 'ok' : 'warn'">{{ e.state === 'published' ? 'En ligne' : 'Hors ligne' }}</span>
      <button v-if="e.state === 'published'" class="btn ghost small" @click="publish(false)">Mettre hors ligne</button>
      <button v-else class="btn small" :disabled="e.issues.length" @click="publish(true)">Mettre en ligne</button></div>
    <div v-if="e.issues.length" class="alert" style="margin:.8rem 0"><b>Avant la mise en ligne :</b><ul style="margin:.3rem 0 0"><li v-for="i in e.issues" :key="i">
      <a v-if="tabFor(i)" href="#" @click.prevent="tab = tabFor(i)">{{ i }}</a><span v-else>{{ i }}</span></li></ul></div>
    <!-- Les onglets les plus utilisés d'abord : Menus, Plats, l'espace public, Réception et paiement, puis le reste. -->
    <div class="tabs">
      <template v-for="(l, k) in TABS" :key="k">
        <button v-show="k !== 'menus' || e.uses_menus" :class="{ on: tab === k }" @click="tab = k">{{ l }}</button>
        <router-link v-if="k === 'items'" :to="`/r/${e.slug}`" class="tablink">Voir mon espace ↗</router-link>
      </template>
      <a :href="`${API_BASE}/api/v1/establishments/${e.slug}/qr.svg?download=1`" class="btn ghost small" style="margin-left:auto;align-self:center">Code QR</a>
    </div>

    <EstablishmentPlan v-if="tab === 'plan'" :establishment-id="e.id" />
    <Accounting v-if="tab === 'accounting'" :establishment-id="e.id" />

    <div v-if="tab === 'info'" class="card stack">
      <label>Nom</label><input v-model="info.name" />
      <label>Type d'établissement</label>
      <select v-model="info.type"><option v-for="a in meta.activities || []" :key="a.code" :value="a.code">{{ a.label }}</option></select>
      <label>Description</label><textarea v-model="info.description" />
      <label>Spécialités</label><input v-model="info.specialties" />
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Téléphone</label><input v-model="info.phone" /></div>
        <div style="flex:1;min-width:160px"><label>WhatsApp</label><input v-model="info.whatsapp" /></div>
        <div style="flex:1;min-width:160px"><label>Email</label><input v-model="info.email" /></div>
      </div>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Contact remise livreur</label><input v-model="info.pickup_contact_name" /></div>
        <div style="flex:1;min-width:160px"><label>Téléphone remise livreur</label><input v-model="info.pickup_contact_phone" /></div>
      </div>
      <label>Indications d'accès</label><input v-model="info.access_instructions" />
      <div class="row" style="align-items:flex-start">
        <div style="flex:1;min-width:200px"><label>Logo</label>
          <img v-if="preview.logo || e.logo_url || e.inherited_logo_url" :src="preview.logo || e.logo_url || e.inherited_logo_url" alt="" class="prev-logo" />
          <p v-if="!e.logo_url && e.inherited_logo_url && !preview.logo" class="small muted">Logo de la structure (par défaut).</p>
          <input type="file" accept="image/*" @change="pick('logo', $event)" /></div>
        <div style="flex:2;min-width:240px"><label>Photo de couverture</label>
          <div v-if="preview.cover || e.cover_url || e.inherited_cover_url" class="prev-cover" :style="`background-image:url('${preview.cover || e.cover_url || e.inherited_cover_url}')`" />
          <p v-if="!e.cover_url && e.inherited_cover_url && !preview.cover" class="small muted">Couverture de la structure (par défaut).</p>
          <input type="file" accept="image/*" @change="pick('cover', $event)" /></div>
      </div>
      <button class="btn" @click="saveInfo">Enregistrer</button>
    </div>

    <div v-if="tab === 'place'" class="card stack">
      <AddressForm v-model="place" />
      <button class="btn" @click="savePlace">Enregistrer la position</button>
    </div>

    <div v-if="tab === 'hours'" class="card stack">
      <p class="small muted">Format : 08:00-14:00, 18:00-23:00 (vide = fermé).</p>
      <div v-for="(d, i) in DAYS" :key="i" class="row"><span style="width:90px">{{ d }}</span><input v-model="hours[`open_${i}`]" style="flex:1" placeholder="Ex. 08:00-23:00 (24 h, vide = fermé)" /></div>
      <button class="btn" @click="saveHours">Enregistrer les horaires</button>
    </div>

    <div v-if="tab === 'modes'" class="card stack">
      <label class="check"><input v-model="modes.dine_in" type="checkbox" /> 🍽️ Sur place</label>
      <label class="check"><input v-model="modes.pickup" type="checkbox" /> 🛍️ À emporter</label>
      <label class="check"><input v-model="modes.delivery" type="checkbox" /> 🛵 Livraison (Y-Transit)</label>
      <p class="small muted">Les clients paient sur Y-Food ; vos ventes vous sont reversées (commission déduite) sur ce numéro :</p>
      <div class="row">
        <div style="flex:1;min-width:160px"><label>Numéro Wave</label><input v-model="modes.wave_number" /></div>
        <div style="flex:1;min-width:160px"><label>Numéro Orange Money</label><input v-model="modes.orange_money_number" /></div>
      </div>
      <div class="row">
        <div style="flex:1;min-width:120px"><label>Commande minimum (F)</label><input v-model="modes.min_order" type="number" /></div>
        <div style="flex:1;min-width:120px"><label>Préparation (min)</label><input v-model="modes.prep_minutes" type="number" /></div>
        <div style="flex:1;min-width:120px"><label>Frais de service (F)</label><input v-model="modes.service_fee" type="number" /></div>
      </div>
      <p class="small">Solde à reverser : <b>{{ money(e.balance) }}</b></p>
      <button class="btn" @click="saveModes">Enregistrer</button>
    </div>

    <div v-if="tab === 'items'">
      <p v-if="e.uses_menus" class="small muted">Vos plats génériques (mafé, soupe kandia…). Ils ne sont vendus qu'à travers les menus où vous les ajoutez.</p>
      <p v-else class="small muted">Vos produits (boissons, glaces, gâteaux…) sont vendus directement dès leur validation. « Masqué » les retire de la vente.</p>
      <div class="row"><div class="spacer" /><button class="btn" @click="editItem({})">+ {{ e.uses_menus ? 'Nouveau plat' : 'Nouveau produit' }}</button></div>
      <div class="table-wrap" style="margin-top:.8rem"><table>
        <thead><tr><th>Plat</th><th>Prix</th><th>Validation</th><th>Disponibilité</th><th></th></tr></thead>
        <tbody><tr v-for="it in items" :key="it.id">
          <td><div class="row"><img v-if="it.images[0]" :src="it.images[0].url" alt="" style="width:44px;height:44px;border-radius:8px;object-fit:cover" />{{ it.name }}
            <span class="tag" :class="it.halal ? 'ok' : 'warn'">{{ it.halal ? 'Halal' : 'Non halal' }}</span></div></td>
          <td>{{ money(it.price) }}</td>
          <td style="max-width:320px"><span class="tag" :class="IV[it.validation_status]?.[1]">{{ IV[it.validation_status]?.[0] || it.validation_status }}</span>
            <span v-if="it.validation_status === 'pending'" class="small muted"> · vérification en cours…</span>
            <div v-if="it.validation_status === 'rejected' && it.verdict" class="small why">
              {{ it.verdict.reasons.join(' ') }}
              <b v-if="it.verdict.removed_images"> {{ it.verdict.removed_images }} photo(s) refusée(s) supprimée(s) : ajoutez-en une autre (« Modifier »).</b></div></td>
          <td><select :value="it.availability" @change="availability(it, $event.target.value)">
            <option value="available">Disponible</option><option value="sold_out">Épuisé</option><option value="hidden">Masqué</option></select></td>
          <td class="right"><div class="row" style="justify-content:flex-end;gap:.4rem;flex-wrap:nowrap">
            <button class="btn ghost small" @click="editItem(it)">Modifier</button>
            <button class="btn ghost small danger" @click="deleteItem(it)">Supprimer</button></div></td>
        </tr></tbody>
      </table></div>
    </div>

    <div v-if="tab === 'menus'">
      <p class="small muted">Créez vos menus (petit-déjeuner, déjeuner, dîner…), choisissez leurs plats et leur horaire, puis publiez-les.
        Hors de son horaire, un menu disparaît automatiquement de la vente.</p>
      <div class="row"><div class="spacer" /><button class="btn" @click="editMenu({})">+ Nouveau menu</button></div>
      <div v-for="m in menus" :key="m.id" class="card stack" style="margin-top:.8rem">
        <div class="row"><strong>{{ m.title }}</strong><span class="muted small">{{ slot(m) }}</span><div class="spacer" />
          <span class="tag" :class="m.status === 'published' ? (m.open_now ? 'ok' : '') : 'warn'">{{ m.status === 'published' ? (m.open_now ? 'En vente' : 'Publié, hors horaire') : (MS[m.status] || m.status) }}</span>
          <button class="btn ghost small" @click="editMenu(m)">Modifier</button>
          <button v-if="m.status !== 'published'" class="btn small" @click="menuAction(m, 'publish')">Publier</button>
          <button v-else class="btn ghost small" @click="menuAction(m, 'unpublish')">Retirer</button>
          <button v-if="m.status !== 'published'" class="btn ghost small" @click="archiveMenu(m)">Supprimer</button></div>
        <div class="row small">
          <span class="muted">Importer les plats de :</span>
          <select @change="importFrom(m, $event.target.value); $event.target.value = ''"><option value="">—</option>
            <option v-for="o in menus.filter((x) => x.id !== m.id)" :key="o.id" :value="o.id">{{ o.title }}</option></select>
          <button class="btn ghost small" @click="selectAll(m, true)">Tout cocher</button>
          <button class="btn ghost small" @click="selectAll(m, false)">Tout décocher</button>
        </div>
        <p v-if="!items.length" class="small muted">Créez d'abord vos plats dans l'onglet « Plats ».</p>
        <div v-for="it in items" :key="it.id" class="row small">
          <label class="check" style="flex:1;margin:0"><input type="checkbox" :checked="!!entry(m, it.id)" @change="toggleEntry(m, it, $event.target.checked)" />
            {{ it.name }} <span class="muted">· {{ money(it.price) }}</span></label>
        </div>
        <button class="btn ghost small" @click="saveEntries(m)">Enregistrer les plats du menu</button>
      </div>
    </div>

    <Modal v-if="menuForm" :title="menuForm.id ? 'Modifier le menu' : 'Nouveau menu'" @close="menuForm = null">
      <label>Nom du menu</label><input v-model="menuForm.title" placeholder="Petit-déjeuner, Déjeuner, Dîner…" list="menu-names" />
      <datalist id="menu-names"><option value="Petit-déjeuner" /><option value="Déjeuner" /><option value="Dîner" /><option value="Menu du jour" /></datalist>
      <div class="row">
        <div style="flex:1"><label>Disponible de</label><TimeSelect v-model="menuForm.available_from" /></div>
        <div style="flex:1"><label>à</label><TimeSelect v-model="menuForm.available_until" /></div>
      </div>
      <p class="small muted">Laissez vide pour toute la journée. « 22:00 à 02:00 » passe minuit.</p>
      <details><summary class="small">Limiter à certaines dates (menu du jour, fête…)</summary>
        <div class="row">
          <div style="flex:1"><label>Du</label><input v-model="menuForm.start_date" type="date" /></div>
          <div style="flex:1"><label>Au</label><input v-model="menuForm.end_date" type="date" /></div>
        </div></details>
      <label>Note (facultatif)</label><input v-model="menuForm.note" />
      <p v-if="menuError" class="alert bad">{{ menuError }}</p>
      <button class="btn block" style="margin-top:1rem" @click="saveMenu">Enregistrer</button>
    </Modal>

    <Modal v-if="item" :title="item.id ? 'Modifier le plat' : 'Nouveau plat'" @close="item = null">
      <label>Nom</label><input v-model="item.name" placeholder="Mafé, soupe kandia…" />
      <div class="row">
        <div style="flex:1"><label>Catégorie</label><select v-model="item.category_code" @change="item.kind = catKind(item.category_code)"><option v-for="c in meta.categories" :key="c.code" :value="c.code">{{ c.label }}</option></select></div>
        <div style="flex:1"><label>Nature</label><select v-model="item.kind"><option v-for="(l, k) in meta.kinds" :key="k" :value="k">{{ l }}</option></select></div>
      </div>
      <label>Cuisine (origine du plat)</label>
      <select v-model="item.cuisine"><option value="">— Non précisée —</option><option v-for="(l, k) in meta.cuisines" :key="k" :value="k">{{ l }}</option></select>
      <div class="row">
        <div style="flex:1"><label>Prix (F)</label><input v-model="item.price" type="number" /></div>
        <div style="flex:1"><label>Unité de vente</label><select v-model="item.sale_unit"><option v-for="(l, k) in meta.units" :key="k" :value="k">{{ l }}</option></select></div>
      </div>
      <label>Halal</label>
      <div class="row">
        <label class="check" style="margin:0"><input v-model="item.halal" type="radio" :value="true" /> Halal</label>
        <label class="check" style="margin:0"><input v-model="item.halal" type="radio" :value="false" /> Non halal (porc, alcool…)</label>
      </div>
      <label>Photo du plat (une seule, obligatoire pour la validation)</label>
      <div class="row">
        <img v-if="photoPreview" :src="photoPreview" alt="" style="width:72px;height:72px;border-radius:10px;object-fit:cover" />
        <img v-else-if="item.images?.[0]" :src="item.images[0].url" alt="" style="width:72px;height:72px;border-radius:10px;object-fit:cover" />
        <span v-if="item.images?.length && photos.length" class="small muted">La nouvelle photo remplacera l'actuelle, puis le plat sera revérifié.</span>
      </div>
      <input type="file" accept="image/*" capture="environment" @change="pickPhoto" />
      <label>Ingrédients</label><textarea v-model="item.ingredients" placeholder="Bœuf, pâte d'arachide, tomate, oignon…" />
      <label>Description</label><textarea v-model="item.description" />
      <p v-if="itemError" class="alert bad">{{ itemError }}</p>
      <button class="btn block" style="margin-top:1rem" @click="saveItem">Enregistrer</button>
      <p class="small muted">Le plat est vérifié automatiquement puis mis en ligne ; vous êtes averti du résultat.</p>
    </Modal>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { pollWhile } from '../../composables/poll'
import TimeSelect from '../../components/TimeSelect.vue'
import { useRoute } from 'vue-router'
import { API_BASE, api, money } from '../../api'
import { toast } from '../../store'
import Modal from '../../components/Modal.vue'
import AddressForm from '../../components/AddressForm.vue'
import EstablishmentPlan from '../../components/EstablishmentPlan.vue'
import Accounting from './Accounting.vue'

// Chaque point « À compléter » mène à l'onglet où le corriger.
const tabFor = (issue) => (issue.includes('Adresse et position') ? 'place' : issue.includes('« Horaires »') ? 'hours'
  : issue.includes('Réception et paiement') ? 'modes' : issue.includes('« Informations »') ? 'info' : '')
const TABS = { menus: 'Menus', items: 'Plats', modes: 'Réception et paiement', info: 'Informations', place: 'Adresse et position', hours: 'Horaires', plan: 'Package', accounting: 'Comptabilité' }
const DAYS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
const IV = { pending: ['Validation en cours', 'warn'], approved: ['Validé', 'ok'], accepted: ['Validé', 'ok'], rejected: ['À corriger', 'bad'], review: ['En vérification', 'warn'], draft: ['Brouillon', ''] }
const MS = { draft: 'Brouillon', scheduled: 'Programmé', published: 'Publié', expired: 'Terminé', archived: 'Archivé' }
const route = useRoute(), id = route.params.id
const e = ref(null), tab = ref(''), items = ref([]), menus = ref([]), meta = ref({ categories: [], kinds: {}, units: {}, cuisines: {} })
const info = reactive({}), files = reactive({ logo: null, cover: null }), preview = reactive({ logo: '', cover: '' }), place = ref({}), hours = reactive({}), modes = reactive({})
const item = ref(null), photos = ref([]), itemError = ref(''), menuForm = ref(null), menuError = ref('')

function fill(x) {
  e.value = x
  Object.assign(info, { name: x.name, description: x.description, specialties: x.specialties, phone: x.phone, whatsapp: x.whatsapp,
    email: x.email, type: (x.activity_codes || [])[0] || '', pickup_contact_name: x.pickup_contact_name || '', pickup_contact_phone: x.pickup_contact_phone || '', access_instructions: x.access_instructions || '' })
  place.value = { region: x.region, department: x.department, commune_code: x.commune_code, address: x.address, lat: x.lat, lng: x.lng }
  for (let i = 0; i < 7; i++) hours[`open_${i}`] = x.hours_text[i] || ''
  const r = x.order_rules
  Object.assign(modes, { dine_in: x.modes.dine_in, pickup: x.modes.pickup, delivery: x.delivery_enabled ?? x.modes.delivery,
    wave_number: x.wave_number, orange_money_number: x.orange_money_number, min_order: r.min_order, prep_minutes: r.prep_minutes, service_fee: r.service_fee })
}
async function load() {
  fill(await api(`/pro/establishments/${id}`))
  if (!tab.value) tab.value = e.value.uses_menus ? 'menus' : 'items'
  const r = await api(`/pro/establishments/${id}/items`)
  items.value = r.items
  meta.value = r
  menus.value = (await api(`/pro/establishments/${id}/menus`)).items
}
const run = async (fn, msg) => { try { await fn(); if (msg) toast(msg) } catch (err) { toast(err.message, 'bad') } }
function pick(kind, ev) {
  const f = ev.target.files[0]
  files[kind] = f || null
  preview[kind] = f ? URL.createObjectURL(f) : ''
}
const saveInfo = () => run(async () => {
  const { type, ...rest } = info
  fill(await api(`/pro/establishments/${id}`, { method: 'POST', body: { ...rest, activity_codes: type ? [type] : [] },
    files: files.logo || files.cover ? { logo: files.logo, cover: files.cover } : undefined }))
  files.logo = files.cover = null
  preview.logo = preview.cover = ''
}, 'Enregistré : validation en cours')
const savePlace = () => run(async () => fill(await api(`/pro/establishments/${id}/location`, { method: 'POST', body: place.value })), 'Position enregistrée')
const saveHours = () => run(async () => fill(await api(`/pro/establishments/${id}/hours`, { method: 'POST', body: hours })), 'Horaires enregistrés')
const saveModes = () => run(async () => fill(await api(`/pro/establishments/${id}/modes`, { method: 'POST',
  body: { ...modes, payment_modes: ['online'] } })), 'Enregistré')
const publish = (p) => run(async () => fill(await api(`/pro/establishments/${id}/publish`, { method: 'POST', body: { publish: p } })))
function editItem(it) {
  itemError.value = ''
  photos.value = []
  photoPreview.value = ''
  const cat = meta.value.categories[0]?.code
  item.value = { category_code: cat, kind: catKind(cat), sale_unit: 'portion', halal: true, cuisine: '', ingredients: '', description: '', ...it }
}
const photoPreview = ref('')
function pickPhoto(ev) {
  const f = ev.target.files[0]
  photos.value = f ? [f] : []
  if (photoPreview.value) URL.revokeObjectURL(photoPreview.value)
  photoPreview.value = f ? URL.createObjectURL(f) : ''
}
async function deleteItem(it) {
  if (!window.confirm(`Supprimer « ${it.name} » ? Il sera retiré de vos menus et sa photo effacée.`)) return
  await run(async () => {
    await api(`/pro/establishments/${id}/items/${it.id}`, { method: 'DELETE' })
    items.value = items.value.filter((x) => x.id !== it.id)
    for (const m of menus.value) m.entries = m.entries.filter((x) => x.item_id !== it.id)
  }, 'Plat supprimé')
}
const catKind = (code) => meta.value.categories.find((c) => c.code === code)?.kind || 'prepared'
async function saveItem() {
  const it = item.value
  const body = { name: it.name, description: it.description, price: it.price, category_code: it.category_code, kind: it.kind,
    sale_unit: it.sale_unit, halal: it.halal ? '1' : '0', cuisine: it.cuisine || '', ingredients: it.ingredients }
  try {
    await api(`/pro/establishments/${id}/items${it.id ? `/${it.id}` : ''}`, { method: 'POST', body, files: { images: photos.value } })
    item.value = null
    toast('Plat enregistré : validation en cours')
    await load()
  } catch (err) { itemError.value = err.message }
}
const availability = (it, v) => run(async () => { Object.assign(it, await api(`/pro/establishments/${id}/items/${it.id}/availability`, { method: 'POST', body: { availability: v } })) })
const entry = (m, itemId) => m.entries.find((x) => x.item_id === itemId)
function toggleEntry(m, it, on) {
  if (on) { if (!entry(m, it.id)) m.entries.push({ item_id: it.id, name: it.name, price: '', quantity_limit: '' }) }
  else m.entries = m.entries.filter((x) => x.item_id !== it.id)
}
const saveEntries = (m) => run(async () => Object.assign(m, await api(`/pro/establishments/${id}/menus/${m.id}/entries`, { method: 'PUT', body: { entries: m.entries } })), 'Menu enregistré')
const archiveMenu = (m) => run(async () => { await api(`/pro/establishments/${id}/menus/${m.id}/archive`, { method: 'POST', body: {} }); menus.value = menus.value.filter((x) => x.id !== m.id) }, 'Menu supprimé')
const menuAction = (m, a) => run(async () => Object.assign(m, await api(`/pro/establishments/${id}/menus/${m.id}/${a}`, { method: 'POST', body: {} })))
const slot = (m) => [m.available_from || m.available_until ? `${m.available_from || '00:00'} – ${m.available_until || '23:59'}` : 'Toute la journée',
  m.start_date || m.end_date ? `du ${m.start_date || '…'} au ${m.end_date || '…'}` : 'chaque jour'].join(' · ')
const importFrom = (m, otherId) => { const o = menus.value.find((x) => x.id === otherId); if (o) o.entries.forEach((e) => toggleEntry(m, { id: e.item_id, name: e.name }, true)) }
const selectAll = (m, on) => { if (on) items.value.forEach((it) => toggleEntry(m, it, true)); else m.entries = [] }
function editMenu(m) {
  menuError.value = ''
  menuForm.value = { title: '', available_from: '', available_until: '', start_date: '', end_date: '', note: '', ...m }
  for (const k of ['available_from', 'available_until', 'start_date', 'end_date', 'note']) menuForm.value[k] = menuForm.value[k] || ''
}
async function saveMenu() {
  const f = menuForm.value
  const body = { title: f.title, available_from: f.available_from, available_until: f.available_until, start_date: f.start_date, end_date: f.end_date, note: f.note }
  try {
    const saved = await api(`/pro/establishments/${id}/menus${f.id ? `/${f.id}` : ''}`, { method: f.id ? 'PATCH' : 'POST', body })
    const i = menus.value.findIndex((x) => x.id === saved.id)
    if (i >= 0) menus.value[i] = saved; else menus.value.push(saved)
    menuForm.value = null
    toast(f.id ? 'Menu modifié' : 'Menu créé : ajoutez ses plats puis publiez-le')
  } catch (err) { menuError.value = err.message }
}
onMounted(load)
// Verdict de Y-GPU : la page se met à jour d'elle-même (plats et fiche de l'établissement) et dit pourquoi en cas de refus.
pollWhile(() => items.value.some((it) => it.validation_status === 'pending') || e.value?.validation_status === 'pending', async () => {
  const before = Object.fromEntries(items.value.map((it) => [it.id, it.validation_status]))
  const r = await api(`/pro/establishments/${id}/items`)
  items.value = r.items
  for (const it of r.items) {
    if (before[it.id] !== 'pending' || it.validation_status === 'pending') continue
    if (it.validation_status === 'accepted') toast(`« ${it.name} » validé : il est en ligne.`)
    else if (it.validation_status === 'rejected') toast(`« ${it.name} » refusé : ${(it.verdict?.reasons || []).join(' ')}`, 'bad')
    else if (it.validation_status === 'review') toast(`« ${it.name} » : un responsable Y-Food vérifie la fiche.`, 'warn')
  }
  if (e.value?.validation_status === 'pending') {
    const fresh = await api(`/pro/establishments/${id}`)
    if (fresh.validation_status !== 'pending') {
      Object.assign(e.value, { validation_status: fresh.validation_status, state: fresh.state, issues: fresh.issues, logo_url: fresh.logo_url, cover_url: fresh.cover_url, inherited_logo_url: fresh.inherited_logo_url, inherited_cover_url: fresh.inherited_cover_url })
      toast(fresh.validation_status === 'accepted' ? 'Établissement validé.' : "L'établissement n'a pas été validé : voir les points à corriger.", fresh.validation_status === 'accepted' ? 'ok' : 'bad')
    }
  }
}, 5000)
</script>

<style scoped>
.tablink { padding: .65rem 1rem; white-space: nowrap; font-weight: 600; color: var(--navy-2); align-self: center; }
.prev-logo { width: 84px; height: 84px; border-radius: 16px; object-fit: cover; border: 1px solid var(--line); margin-bottom: .4rem; }
.prev-cover { height: 110px; border-radius: 14px; background: var(--navy) center/cover; margin-bottom: .4rem; }
</style>
<style scoped>
.why { color: var(--bad); margin-top: .3rem; line-height: 1.4; }
</style>
