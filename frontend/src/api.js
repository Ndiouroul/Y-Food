// Client de l'API Y-Food (/api/v1). Toute la logique métier est côté serveur : ici, on affiche et on envoie.
// Web : même origine (nginx relaie /api). Application mobile (Capacitor) : VITE_API_BASE = https://api.…
export const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '')

export class ApiError extends Error {
  constructor(status, message, code) {
    super(message)
    this.status = status
    this.code = code
  }
}

export function token() {
  return localStorage.getItem('yf_token') || ''
}

export async function api(path, { method = 'GET', body, files, headers = {} } = {}) {
  const h = { Accept: 'application/json', ...headers }
  const t = token()
  if (t) h.Authorization = `Bearer ${t}`
  let payload
  if (files) {
    payload = new FormData()
    for (const [k, v] of Object.entries(body || {})) {
      if (Array.isArray(v)) v.forEach((x) => payload.append(k, x))
      else if (v !== undefined && v !== null) payload.append(k, v)
    }
    for (const [k, f] of Object.entries(files)) {
      if (Array.isArray(f)) f.forEach((x) => payload.append(k, x))
      else if (f) payload.append(k, f)
    }
  } else if (body !== undefined) {
    h['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  let resp
  try {
    resp = await fetch(`${API_BASE}/api/v1${path}`, { method, headers: h, body: payload })
  } catch {
    throw new ApiError(0, 'Connexion impossible : vérifiez votre réseau.', 'network')
  }
  let data = null
  try {
    data = await resp.json()
  } catch {
    /* réponse vide */
  }
  if (!resp.ok || (data && data.success === false)) {
    if (resp.status === 401 && t) {
      localStorage.removeItem('yf_token')
    }
    throw new ApiError(resp.status, data?.message || `Erreur ${resp.status}`, data?.code)
  }
  return data ? withBase(data.data) : null
}

// Les médias sont renvoyés en chemins relatifs (/media/…) : sur mobile, on les préfixe de l'adresse de l'API.
function withBase(v) {
  if (!API_BASE || v === null || typeof v !== 'object') return typeof v === 'string' && API_BASE && v.startsWith('/media/') ? API_BASE + v : v
  if (Array.isArray(v)) return v.map(withBase)
  for (const k of Object.keys(v)) v[k] = withBase(v[k])
  return v
}

export const money = (v) => (v === null || v === undefined || v === '' ? '' :
  `${Number(v).toLocaleString('fr-FR', { maximumFractionDigits: 0 })} F`)

export const when = (iso) => (iso ? new Date(iso).toLocaleString('fr-FR', {
  day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Africa/Dakar' }) : '')

export function newKey(prefix = 'k') {
  const r = crypto.getRandomValues(new Uint8Array(12))
  return `${prefix}-${Array.from(r, (b) => b.toString(16).padStart(2, '0')).join('')}`
}
