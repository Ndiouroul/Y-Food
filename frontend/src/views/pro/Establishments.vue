<template>
  <div>
    <div class="row"><h1 style="margin:0">Établissements</h1><div class="spacer" /><button class="btn" @click="openNew">+ Créer un établissement</button></div>
    <p class="muted" style="margin:.3rem 0 0">Vos établissements : touchez-en un pour gérer ses menus, ses plats et ses commandes.</p>
    <div class="est-grid">
      <router-link v-for="e in owned" :key="e.id" :to="`/pro/etablissements/${e.id}`" class="est-card">
        <div class="est-cover" :style="e.cover_url ? `background-image:url('${e.cover_url}')` : ''">
          <span class="est-state" :class="e.state === 'published' ? 'ok' : 'off'">{{ e.state === 'published' ? '● En ligne' : '○ Hors ligne' }}</span>
        </div>
        <div class="est-body">
          <div class="est-logo"><img v-if="e.logo_url" :src="e.logo_url" alt="" /><span v-else>{{ (e.name || '?')[0] }}</span></div>
          <strong class="est-name">{{ e.name }}</strong>
          <div class="small muted">{{ e.type_label || 'Type à choisir' }}<template v-if="e.structure_name"> · {{ e.structure_name }}</template></div>
          <Stars :stars="e.stars" :votes="e.votes" show-count />
          <div v-if="e.address" class="small est-addr">📍 {{ e.address }}</div>
          <div class="row small" style="margin-top:.6rem;gap:.35rem">
            <span class="tag" :class="VS[e.validation_status]?.[1]">{{ VS[e.validation_status]?.[0] }}</span>
            <span v-if="pending(e)" class="tag warn">{{ pending(e) }} commande(s) en cours</span>
          </div>
          <span class="est-go">Gérer →</span>
        </div>
      </router-link>
      <button type="button" class="est-card est-new" @click="openNew">
        <span class="est-plus">+</span>
        <strong>Créer un établissement</strong>
        <span class="small muted">Restaurant, fast-food, pâtisserie, boutique…</span>
      </button>
    </div>
    <Modal v-if="open" title="Nouvel établissement" @close="open = false">
      <label>Structure</label>
      <select v-model="f.account_id"><option v-for="s in structures" :key="s.id" :value="s.id">{{ s.name }}</option></select>
      <label>Nom de l'établissement</label><input v-model="f.name" placeholder="Ex. Chez Awa Médina" />
      <label>Type d'établissement</label>
      <select v-model="f.type"><option value="" disabled>Choisir…</option>
        <optgroup v-for="(list, fam) in families" :key="fam" :label="FAMILIES[fam] || fam">
          <option v-for="a in list" :key="a.code" :value="a.code">{{ a.label }}</option></optgroup></select>
      <p v-if="f.type" class="small muted" style="margin:.3rem 0 0">{{ MENUS.includes(f.type) ? 'Vous publierez vos plats à travers des menus (petit-déjeuner, déjeuner, dîner…).' : 'Vous publierez vos produits directement, sans menu.' }}</p>
      <div class="row">
        <div style="flex:1;min-width:150px"><label>Téléphone</label><input v-model="f.phone" inputmode="tel" /></div>
        <div style="flex:1;min-width:150px"><label>Email <span class="muted">(facultatif)</span></label><input v-model="f.email" type="email" /></div>
      </div>
      <AddressForm :key="formKey" v-model="addr" />
      <p class="small muted">Photo et couverture : à ajouter ensuite, dans la fiche de l'établissement.</p>
      <p v-if="error" class="alert bad">{{ error }}</p>
      <button class="btn block" style="margin-top:1rem" :disabled="busy" @click="create">Créer</button>
    </Modal>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api'
import Stars from '../../components/Stars.vue'
import { store } from '../../store'
import { pollWhile } from '../../composables/poll'
import Modal from '../../components/Modal.vue'
import AddressForm from '../../components/AddressForm.vue'

const VS = { pending: ['Validation en cours', 'warn'], accepted: ['Validé', 'ok'], rejected: ['À corriger', 'bad'], review: ['En vérification', 'warn'] }
const router = useRouter()
const structures = ref([]), workplaces = ref([]), open = ref(false), busy = ref(false), error = ref('')
const f = reactive({ account_id: '', name: '', type: '', phone: '', email: '' })
const activities = ref([])
const FAMILIES = { restauration: 'Restauration', commerce: 'Commerce alimentaire', fourniture: 'Fourniture', production: 'Production' }
const MENUS = ref([])
const families = computed(() => activities.value.reduce((acc, a) => { (acc[a.family] ||= []).push(a); return acc }, {}))
const addr = ref({}), formKey = ref(0)
// Les coordonnées de la structure pré-remplissent le nouvel établissement : rien à ressaisir s'il est au même endroit.
function openNew() {
  const s = structures.value.find((x) => x.id === f.account_id) || structures.value[0]
  if (s) {
    f.phone ||= s.phone || ''
    f.email ||= s.email || ''
    if (!addr.value.address && !addr.value.lat) addr.value = { address: s.address || '', ...(s.lat ? { lat: s.lat, lng: s.lng } : {}) }
    formKey.value++
  }
  open.value = true
}
const pending = (e) => Object.values(e.counts || {}).reduce((a, b) => a + b, 0)
const owned = computed(() => workplaces.value.filter((w) => w.owner))
async function load() {
  const r = await api('/pro')
  structures.value = r.structures
  workplaces.value = r.workplaces
  if (!f.account_id && r.structures[0]) f.account_id = r.structures[0].id
}
async function create() {
  busy.value = true; error.value = ''
  if (!addr.value.lat) { error.value = "Position manquante : touchez « Utiliser ma position actuelle » en étant sur place, dans l'établissement."; busy.value = false; return }
  try {
    const { type, ...rest } = f
    const e = await api('/pro/establishments', { method: 'POST', body: { ...rest, activity_codes: type ? [type] : [], ...addr.value } })
    store.user = await api('/me')
    router.push(`/pro/etablissements/${e.id}`)
  } catch (err) { error.value = err.message } finally { busy.value = false }
}
onMounted(async () => { load(); const r = await api('/referentials'); activities.value = r.activities; MENUS.value = r.menu_activities || [] })
pollWhile(() => owned.value.some((e) => ['pending', 'review'].includes(e.validation_status)), load)
</script>

<style scoped>
.est-grid { display: grid; gap: 1.2rem; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); margin-top: 1.1rem; }
.est-card { display: flex; flex-direction: column; background: #fff; border: 1px solid var(--line); border-radius: 18px;
  overflow: hidden; color: inherit; text-decoration: none; box-shadow: 0 4px 18px rgba(15, 23, 42, .06);
  transition: transform .15s ease, box-shadow .15s ease; text-align: left; padding: 0; font: inherit; cursor: pointer; }
.est-card:hover { transform: translateY(-3px); box-shadow: 0 10px 28px rgba(15, 23, 42, .13); }
.est-cover { position: relative; height: 120px; background: linear-gradient(135deg, var(--navy, #0f2747), #1e3a8a 60%, var(--brand, #f97316));
  background-size: cover; background-position: center; }
.est-cover::after { content: ''; position: absolute; inset: 0; background: linear-gradient(180deg, transparent 45%, rgba(0, 0, 0, .35)); }
.est-state { position: absolute; top: .6rem; right: .6rem; z-index: 1; font-size: .75rem; font-weight: 700; padding: .2rem .6rem;
  border-radius: 999px; background: rgba(255, 255, 255, .92); }
.est-state.ok { color: var(--ok); } .est-state.off { color: var(--muted, #64748b); }
.est-body { position: relative; padding: 2.4rem 1rem 1rem; display: flex; flex-direction: column; gap: .2rem; flex: 1; }
.est-logo { position: absolute; top: -34px; left: 1rem; width: 64px; height: 64px; border-radius: 16px; background: #fff;
  border: 3px solid #fff; box-shadow: 0 4px 14px rgba(15, 23, 42, .18); overflow: hidden; display: grid; place-items: center;
  font-weight: 800; font-size: 1.6rem; color: var(--brand, #f97316); }
.est-logo img { width: 100%; height: 100%; object-fit: cover; }
.est-name { font-size: 1.08rem; color: var(--navy, #0f2747); }
.est-addr { color: var(--navy-2, #334155); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.est-go { margin-top: auto; padding-top: .7rem; font-weight: 700; color: var(--brand, #f97316); font-size: .9rem; }
.est-new { align-items: center; justify-content: center; gap: .4rem; min-height: 260px; border: 2px dashed var(--line);
  background: var(--brand-soft); box-shadow: none; text-align: center; padding: 1rem; }
.est-new:hover { border-color: var(--brand, #f97316); }
.est-plus { width: 56px; height: 56px; border-radius: 50%; display: grid; place-items: center; font-size: 2rem; color: #fff;
  background: var(--brand, #f97316); box-shadow: 0 6px 16px rgba(249, 115, 22, .35); }
</style>
