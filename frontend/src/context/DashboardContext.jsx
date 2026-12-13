/**
 * ============================================================
 * DashboardContext — Manages dashboard chart panels
 * ============================================================
 * Stores pinned query results in session storage for
 * Power BI–style multi-chart dashboard view.
 *
 * Architecture:
 *   - Charts are stored in sessionStorage (per-session)
 *   - Each chart panel has: id, query, data, visualization,
 *     insights, and timestamp
 *   - Supports add, remove, and clear operations
 * ============================================================
 */

import React, { createContext, useState, useEffect, useRef } from 'react'
import { useAuth } from '../hooks/useAuth'

export const DashboardContext = createContext(null)

const STORAGE_KEY = 'dashboard_panels'
const OWNER_KEY = 'dashboard_owner'

function readOwner() {
    try { return sessionStorage.getItem(OWNER_KEY) } catch { return null }
}

export function DashboardProvider({ children }) {
    const { user, loading } = useAuth()
    const [panels, setPanels] = useState(() => {
        // Load from sessionStorage on mount
        try {
            const stored = sessionStorage.getItem(STORAGE_KEY)
            return stored ? JSON.parse(stored) : []
        } catch {
            return []
        }
    })

    // A different user (or sign-out) must never see the previous user's charts.
    // While the session is being restored after a page load `user` is briefly
    // null, so wait for auth to finish before deciding anything.
    const owner = user?.username || null
    const ownerRef = useRef(readOwner())
    useEffect(() => {
        if (loading) return
        if (ownerRef.current !== owner) {
            if (ownerRef.current !== null || !owner) setPanels([])
            ownerRef.current = owner
            try {
                if (owner) sessionStorage.setItem(OWNER_KEY, owner)
                else sessionStorage.removeItem(OWNER_KEY)
            } catch { /* storage unavailable */ }
        }
    }, [owner, loading])

    // Persist to sessionStorage on every change
    useEffect(() => {
        try {
            sessionStorage.setItem(STORAGE_KEY, JSON.stringify(panels))
        } catch {
            // Quota exceeded (very large pinned tables) — keep in memory only
        }
    }, [panels])

    /**
     * Add a query result to the dashboard.
     * @param {object} panel - { query, data, visualization, insights, generatedCode }
     */
    const addPanel = (panel) => {
        const newPanel = {
            id: Date.now().toString(),
            ...panel,
            addedAt: new Date().toISOString(),
        }
        setPanels((prev) => [newPanel, ...prev])
    }

    /**
     * Remove a panel by ID.
     */
    const removePanel = (panelId) => {
        setPanels((prev) => prev.filter((p) => p.id !== panelId))
    }

    /**
     * Clear all panels from the dashboard.
     */
    const clearPanels = () => {
        setPanels([])
    }

    return (
        <DashboardContext.Provider value={{ panels, addPanel, removePanel, clearPanels }}>
            {children}
        </DashboardContext.Provider>
    )
}
