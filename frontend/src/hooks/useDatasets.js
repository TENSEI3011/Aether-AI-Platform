/**
 * useDatasets — Hook to access DatasetContext
 */

import { useContext } from 'react'
import { DatasetContext } from '../context/DatasetContext'

export function useDatasets() {
    const ctx = useContext(DatasetContext)
    if (!ctx) {
        throw new Error('useDatasets must be used within a DatasetProvider')
    }
    return ctx
}
