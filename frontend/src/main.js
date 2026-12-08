import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { loadMe } from './store'
import './style.css'

loadMe().then(() => {
  createApp(App).use(router).mount('#app')
})

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}))
}
