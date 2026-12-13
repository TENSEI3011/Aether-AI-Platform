/**
 * ============================================================
 * Axios Client — Configured HTTP client
 * ============================================================
 * Automatically attaches the JWT to every request and handles
 * expired sessions. In production the API is served from the
 * same origin, so VITE_API_URL is normally left empty.
 * ============================================================
 */

import axios from 'axios'

const API_BASE = import.meta.env.VITE_API_URL || ''

const axiosClient = axios.create({
    baseURL: `${API_BASE}/api`,
    // Free-tier hosts can take ~a minute to wake from sleep
    timeout: 120000,
    // Note: Do NOT set Content-Type globally.
    // Axios sets it automatically per-request:
    //   JSON body   → application/json
    //   FormData    → multipart/form-data  (file uploads)
})

// Auth endpoints return 401 for bad credentials — that is not an expired session
const AUTH_ENDPOINTS = ['/auth/login', '/auth/register', '/auth/demo']

// ── Request interceptor: attach JWT ──────────────────────
axiosClient.interceptors.request.use((config) => {
    const token = localStorage.getItem('token')
    if (token) {
        config.headers.Authorization = `Bearer ${token}`
    }
    return config
})

// ── Response interceptor: handle expired sessions ────────
axiosClient.interceptors.response.use(
    (response) => response,
    (error) => {
        const url = error.config?.url || ''
        const isAuthCall = AUTH_ENDPOINTS.some((path) => url.endsWith(path))
        if (error.response?.status === 401 && !isAuthCall && localStorage.getItem('token')) {
            localStorage.removeItem('token')
            if (!window.location.pathname.startsWith('/login')) {
                window.location.assign('/login?expired=1')
            }
        }
        return Promise.reject(error)
    }
)

/**
 * Turn any API error into a short, human-readable message.
 */
export function getErrorMessage(err, fallback = 'Something went wrong. Please try again.') {
    if (err?.code === 'ECONNABORTED') return 'The server took too long to respond. Please try again.'
    if (!err?.response) return 'Cannot reach the server. It may be waking up — please retry in a few seconds.'
    const detail = err.response.data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
        // FastAPI validation errors: [{loc, msg}, ...]
        return detail.map((d) => d.msg?.replace(/^Value error, /, '')).filter(Boolean).join(' · ') || fallback
    }
    if (err.response.status === 429) return 'Too many requests — please wait a moment.'
    return fallback
}

export default axiosClient
