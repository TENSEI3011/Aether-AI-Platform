/**
 * DatasetPicker — choose one of the user's datasets
 * Shows an "upload / try a sample" prompt when there are none.
 */

import React from 'react'
import { Link } from 'react-router-dom'
import { useDatasets } from '../hooks/useDatasets'

function describe(ds) {
    const parts = [ds.filename]
    if (ds.rows != null) parts.push(`${Number(ds.rows).toLocaleString()} rows`)
    if (ds.columns != null) parts.push(`${ds.columns} cols`)
    return parts.join(' · ')
}

function DatasetPicker({ label = 'Dataset', style }) {
    const { datasets, selectedId, select, loading } = useDatasets()

    if (!loading && datasets.length === 0) {
        return (
            <div className="input-group" style={{ marginBottom: 0, ...style }}>
                <label>{label}</label>
                <div className="dataset-empty">
                    No datasets yet — <Link to="/upload">upload a file or load a sample dataset →</Link>
                </div>
            </div>
        )
    }

    return (
        <div className="input-group" style={{ marginBottom: 0, ...style }}>
            <label htmlFor="dataset-picker">{label}</label>
            <select
                id="dataset-picker"
                className="input-field"
                value={selectedId}
                onChange={(e) => select(e.target.value)}
                disabled={loading && datasets.length === 0}
            >
                {loading && datasets.length === 0 && <option value="">Loading…</option>}
                {datasets.map((ds) => (
                    <option key={ds.dataset_id} value={ds.dataset_id}>
                        {describe(ds)}
                    </option>
                ))}
            </select>
        </div>
    )
}

export default DatasetPicker
