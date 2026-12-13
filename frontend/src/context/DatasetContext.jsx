/**
 * ============================================================
 * DatasetContext — the user's datasets + the active selection
 * ============================================================
 * Replaces typing a "Dataset ID" on every page: the selected
 * dataset is shared by Query, Anomalies, Clustering and
 * Forecast, and remembered across reloads.
 * ============================================================
 */

import React, { createContext, useCallback, useEffect, useMemo, useState } from 'react'
import { useAuth } from '../hooks/useAuth'
import { listDatasets, deleteDataset, addSampleDataset } from '../api/datasets'

export const DatasetContext = createContext(null)

const STORAGE_KEY = 'selected_dataset_id'

export function DatasetProvider({ children }) {
    const { user } = useAuth()
    const [datasets, setDatasets] = useState([])
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')
    const [selectedId, setSelectedId] = useState(() => localStorage.getItem(STORAGE_KEY) || '')

    const select = useCallback((id) => {
        const value = id ? String(id) : ''
        setSelectedId(value)
        if (value) localStorage.setItem(STORAGE_KEY, value)
        else localStorage.removeItem(STORAGE_KEY)
    }, [])

    const refresh = useCallback(async () => {
        setLoading(true)
        setError('')
        try {
            const rows = await listDatasets()
            setDatasets(rows)
            // Keep the selection valid: fall back to the newest dataset
            setSelectedId((current) => {
                const stillExists = rows.some((d) => d.dataset_id === current)
                const next = stillExists ? current : rows[0]?.dataset_id || ''
                if (next) localStorage.setItem(STORAGE_KEY, next)
                else localStorage.removeItem(STORAGE_KEY)
                return next
            })
            return rows
        } catch {
            setError('Could not load your datasets.')
            return []
        } finally {
            setLoading(false)
        }
    }, [])

    // Load when a user signs in; reset on sign-out
    useEffect(() => {
        if (user) {
            setSelectedId(localStorage.getItem(STORAGE_KEY) || '')
            refresh()
        } else {
            setDatasets([])
            setSelectedId('')
        }
    }, [user, refresh])

    const remove = useCallback(async (id) => {
        await deleteDataset(id)
        await refresh()
    }, [refresh])

    const addSample = useCallback(async (key) => {
        const created = await addSampleDataset(key)
        await refresh()
        select(created.dataset_id)
        return created
    }, [refresh, select])

    const selected = useMemo(
        () => datasets.find((d) => d.dataset_id === selectedId) || null,
        [datasets, selectedId],
    )

    const value = { datasets, selected, selectedId, loading, error, select, refresh, remove, addSample }
    return <DatasetContext.Provider value={value}>{children}</DatasetContext.Provider>
}
