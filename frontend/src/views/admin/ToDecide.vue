<template>
  <div>
    <h1>À trancher</h1>
    <p class="small muted">Éléments que Y-GPU n'a pas su juger. Règle : tout se vend, sauf ce qui est interdit aux mineurs (sexe, pornographie, contenu indécent).</p>
    <p v-if="!data.reviews.length && !data.items.length" class="muted">Rien à trancher.</p>
    <div v-for="r in data.reviews" :key="r.entity_type + r.entity_id" class="card stack" style="margin-top:.8rem">
      <div class="row"><strong>{{ r.review?.title || r.entity_type }}</strong><span class="tag">{{ r.entity_type }}</span></div>
      <pre class="small" style="white-space:pre-wrap;margin:0">{{ summary(r.review) }}</pre>
      <p class="small muted">Motifs : {{ (r.result?.detected_issues || r.result?.issues || []).join(' · ') || '—' }}</p>
      <div class="row"><input v-model="notes[r.entity_id]" placeholder="Note (obligatoire pour refuser)" style="flex:1" />
        <button class="btn ok small" @click="decide(r.entity_type, r.entity_id, 'accepted')">Accepter</button>
        <button class="btn danger small" @click="decide(r.entity_type, r.entity_id, 'rejected')">Refuser</button></div>
    </div>
    <div v-for="j in data.items" :key="j.job_id" class="card stack" style="margin-top:.8rem">
      <div class="row"><strong>{{ j.name }}</strong><span class="tag">plat · v{{ j.version }}</span></div>
      <p class="small muted">{{ (j.reasons || []).join(' · ') }}</p>
      <div class="row"><input v-model="notes[j.job_id]" placeholder="Note (obligatoire pour refuser)" style="flex:1" />
        <button class="btn ok small" @click="decide('item', j.item_id, 'accepted', j.job_id)">Accepter</button>
        <button class="btn danger small" @click="decide('item', j.item_id, 'rejected', j.job_id)">Refuser</button></div>
    </div>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { api } from '../../api'
import { toast } from '../../store'
const data = ref({ reviews: [], items: [] }), notes = reactive({})
const summary = (rv) => Object.entries(rv?.fields || rv || {}).filter(([, v]) => typeof v === 'string').map(([k, v]) => `${k} : ${v}`).join('\n')
async function load() { data.value = await api('/admin/to-decide') }
async function decide(entity_type, entity_id, status, job_id) {
  try {
    await api('/admin/decide', { method: 'POST', body: { entity_type, entity_id, status, job_id, note: notes[job_id || entity_id] || '' } })
    toast('Décision enregistrée'); await load()
  } catch (e) { toast(e.message, 'bad') }
}
onMounted(load)
</script>
