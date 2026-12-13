/**
 * ============================================================
 * AuthContext — JWT authentication state management
 * ============================================================
 * Provides login, register, demo, logout functions and token
 * state to all components via React Context.
 * ============================================================
 */

import React, { createContext, useState, useEffect, useCallback } from 'react'
import { loginUser, registerUser, startDemo, getMe } from '../api/auth'

export const AuthContext = createContext(null)

// Per-user client state that must not leak to the next person on this browser
const USER_SCOPED_KEYS = ['selected_dataset_id']
const USER_SCOPED_SESSION_KEYS = ['dashboard_panels']

function clearUserState() {
    USER_SCOPED_KEYS.forEach((k) => localStorage.removeItem(k))
    USER_SCOPED_SESSION_KEYS.forEach((k) => sessionStorage.removeItem(k))
}

export function AuthProvider({ children }) {
    const [user, setUser] = useState(null)
    const [token, setToken] = useState(localStorage.getItem('token'))
    const [loading, setLoading] = useState(true)

    // On mount, verify existing token
    useEffect(() => {
        if (token) {
            getMe(token)
                .then((userData) => setUser(userData))
                .catch(() => {
                    // Token expired or invalid
                    localStorage.removeItem('token')
                    setToken(null)
                })
                .finally(() => setLoading(false))
        } else {
            setLoading(false)
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    const startSession = useCallback(async (accessToken) => {
        clearUserState()
        localStorage.setItem('token', accessToken)
        setToken(accessToken)
        const userData = await getMe(accessToken)
        setUser(userData)
        return userData
    }, [])

    const login = useCallback(async (username, password) => {
        const data = await loginUser(username, password)
        await startSession(data.access_token)
        return data
    }, [startSession])

    const register = useCallback(async (username, email, password) => {
        const data = await registerUser(username, email, password)
        await startSession(data.access_token)
        return data
    }, [startSession])

    /** One-click demo: temporary guest account with a sample dataset. */
    const demo = useCallback(async () => {
        const data = await startDemo()
        await startSession(data.access_token)
        if (data.dataset_id) localStorage.setItem('selected_dataset_id', String(data.dataset_id))
        return data
    }, [startSession])

    const logout = useCallback(() => {
        localStorage.removeItem('token')
        clearUserState()
        setToken(null)
        setUser(null)
    }, [])

    return (
        <AuthContext.Provider value={{ user, token, loading, login, register, demo, logout }}>
            {children}
        </AuthContext.Provider>
    )
}
