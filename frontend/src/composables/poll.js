// Rafraîchit une page tant qu'un élément attend le verdict de Y-GPU (validation asynchrone).
import { onMounted, onUnmounted } from 'vue'

export function pollWhile(isWaiting, refresh, every = 8000) {
  let timer = null
  const tick = async () => {
    if (document.visibilityState === 'visible' && isWaiting()) {
      try { await refresh() } catch { /* nouvel essai au prochain tour */ }
    }
  }
  onMounted(() => { timer = setInterval(tick, every) })
  onUnmounted(() => clearInterval(timer))
}
