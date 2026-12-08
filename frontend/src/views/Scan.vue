<template>
  <!-- Scanner le code QR d'une boutique : ouvre directement la page de l'établissement. -->
  <div class="scan stack">
    <h1 style="margin:0">Scanner une boutique</h1>
    <p class="small muted" style="margin:0">Visez le code QR affiché par l'établissement (vitrine, table, affiche) : sa page s'ouvre directement.</p>

    <div class="viewer" :class="{ live: running }">
      <video ref="video" playsinline muted />
      <div v-if="running" class="frame"><span /></div>
      <div v-else class="idle">
        <span class="big">📷</span>
        <p v-if="error" class="small">{{ error }}</p>
        <button class="btn" @click="start">{{ error ? 'Réessayer' : 'Activer la caméra' }}</button>
      </div>
    </div>
    <p v-if="running" class="small muted center" style="margin:0">Recherche d'un code QR…</p>

    <div class="card stack">
      <strong>La caméra ne s'ouvre pas ?</strong>
      <label class="btn ghost" style="text-align:center;cursor:pointer">📸 Prendre une photo du code
        <input type="file" accept="image/*" capture="environment" hidden @change="fromPhoto" /></label>
      <div class="row"><input v-model="manual" placeholder="Ou collez le lien du code QR" style="flex:1" @keyup.enter="open(manual)" />
        <button class="btn ghost small" @click="open(manual)">Ouvrir</button></div>
    </div>
    <canvas ref="canvas" hidden />
  </div>
</template>
<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { toast } from '../store'

const router = useRouter()
const video = ref(null), canvas = ref(null), running = ref(false), error = ref(''), manual = ref('')
let stream = null, raf = 0, detector = null, jsQR = null, busy = false

// Lien d'une boutique Y-Food (/r/<slug>) ou d'un plat (/plat/<id>), quel que soit le domaine d'origine du code.
function target(text) {
  let url
  try { url = new URL(String(text || '').trim(), window.location.origin) } catch { return null }
  const shop = url.pathname.match(/^\/r\/([A-Za-z0-9_-]+)\/?$/)
  if (shop) return { path: `/r/${shop[1]}`, query: { src: 'qr' } }
  const dish = url.pathname.match(/^\/plat\/([A-Za-z0-9_-]+)\/?$/)
  if (dish) return { path: `/plat/${dish[1]}` }
  return null
}
function open(text) {
  const t = target(text)
  if (!t) { toast("Ce code QR n'est pas celui d'une boutique Y-Food.", 'bad'); return false }
  stop()
  if (navigator.vibrate) navigator.vibrate(80)
  router.push(t)
  return true
}

async function decoder() {
  if (!detector && 'BarcodeDetector' in window) {
    try { if ((await window.BarcodeDetector.getSupportedFormats()).includes('qr_code')) detector = new window.BarcodeDetector({ formats: ['qr_code'] }) } catch { detector = null }
  }
  if (!detector && !jsQR) jsQR = (await import('jsqr')).default
}
async function read(source, w, h) {
  if (detector) {
    const codes = await detector.detect(source)
    return codes[0]?.rawValue || ''
  }
  const c = canvas.value, ctx = c.getContext('2d', { willReadFrequently: true })
  const scale = Math.min(1, 800 / Math.max(w, h))
  c.width = Math.round(w * scale); c.height = Math.round(h * scale)
  ctx.drawImage(source, 0, 0, c.width, c.height)
  return jsQR(ctx.getImageData(0, 0, c.width, c.height).data, c.width, c.height, { inversionAttempts: 'attemptBoth' })?.data || ''
}

async function start() {
  error.value = ''
  if (!navigator.mediaDevices?.getUserMedia) {
    error.value = window.isSecureContext ? 'Caméra indisponible sur cet appareil.' : 'La caméra demande une connexion sécurisée (https).'
    return
  }
  try {
    await decoder()
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false })
    video.value.srcObject = stream
    await video.value.play()
    running.value = true
    tick()
  } catch (e) {
    stop()
    error.value = e?.name === 'NotAllowedError' ? "Accès à la caméra refusé : autorisez-le dans le navigateur, ou prenez une photo du code."
      : 'Impossible d’ouvrir la caméra.'
  }
}
async function tick() {
  if (!running.value) return
  const v = video.value
  if (!busy && v.readyState >= 2 && v.videoWidth) {
    busy = true
    try {
      const text = await read(v, v.videoWidth, v.videoHeight)
      if (text && target(text)) { open(text); return }
    } catch { /* image suivante */ } finally { busy = false }
  }
  raf = requestAnimationFrame(tick)
}
function stop() {
  running.value = false
  cancelAnimationFrame(raf)
  stream?.getTracks().forEach((t) => t.stop())
  stream = null
}
async function fromPhoto(e) {
  const file = e.target.files?.[0]
  e.target.value = ''
  if (!file) return
  try {
    await decoder()
    const img = await createImageBitmap(file)
    const text = await read(img, img.width, img.height)
    if (!text) { toast('Aucun code QR trouvé sur la photo. Rapprochez-vous et réessayez.', 'bad'); return }
    open(text)
  } catch { toast('Photo illisible.', 'bad') }
}
onMounted(start)
onBeforeUnmount(stop)
</script>
<style scoped>
.scan { max-width: 520px; margin: 0 auto; }
.viewer { position: relative; aspect-ratio: 1; border-radius: 22px; overflow: hidden; background: var(--navy); }
.viewer video { width: 100%; height: 100%; object-fit: cover; display: block; }
.viewer:not(.live) video { visibility: hidden; }
.idle { position: absolute; inset: 0; display: grid; place-content: center; justify-items: center; gap: .6rem; color: #fff; text-align: center; padding: 1.5rem; }
.idle .big { font-size: 3rem; }
.frame { position: absolute; inset: 18%; border-radius: 18px; box-shadow: 0 0 0 999px rgba(2, 29, 74, .45); border: 3px solid var(--brand); }
.frame span { position: absolute; left: 6%; right: 6%; height: 2px; background: var(--brand-light); box-shadow: 0 0 10px var(--brand);
  animation: sweep 1.8s ease-in-out infinite alternate; }
@keyframes sweep { from { top: 8%; } to { top: 92%; } }
</style>
