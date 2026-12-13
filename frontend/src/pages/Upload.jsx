/**
 * ============================================================
 * Datasets Page — upload, sample datasets and dataset library
 * ============================================================
 *   - Drag-and-drop upload with progress, profile + schema cards
 *   - One-click sample datasets (no file needed)
 *   - "Your datasets" list: select, analyse or delete
 * ============================================================
 */

import React, { useState, useRef, useEffect } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { uploadDataset, listSamples } from '../api/datasets'
import { getErrorMessage } from '../api/axiosClient'
import { useDatasets } from '../hooks/useDatasets'

function formatDate(iso) {
    if (!iso) return ''
    const d = new Date(iso.endsWith('Z') || iso.includes('+') ? iso : `${iso}Z`)
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

function Upload() {
    const [file, setFile]         = useState(null)
    const [dragOver, setDragOver] = useState(false)
    const [uploading, setUploading] = useState(false)
    const [progress, setProgress] = useState(0)
    const [result, setResult]     = useState(null)
    const [error, setError]       = useState('')
    const [samples, setSamples]   = useState([])
    const [loadingSample, setLoadingSample] = useState('')
    const fileInput = useRef(null)
    const navigate = useNavigate()
    const { datasets, selectedId, select, refresh, remove, addSample } = useDatasets()

    useEffect(() => {
        listSamples().then(setSamples).catch(() => {})
    }, [])

    const handleSample = async (key) => {
        setLoadingSample(key); setError('')
        try {
            await addSample(key)
            navigate('/query')
        } catch (err) {
            setError(getErrorMessage(err, 'Could not load the sample dataset.'))
        } finally {
            setLoadingSample('')
        }
    }

    const handleDelete = async (ds) => {
        if (!window.confirm(`Delete "${ds.filename}"? This cannot be undone.`)) return
        try {
            await remove(ds.dataset_id)
            if (result?.dataset_id === ds.dataset_id) setResult(null)
        } catch (err) {
            setError(getErrorMessage(err, 'Could not delete the dataset.'))
        }
    }

    const analyse = (id) => {
        select(id)
        navigate('/query')
    }

    const handleDrop = (e) => {
        e.preventDefault()
        setDragOver(false)
        const droppedFile = e.dataTransfer.files[0]
        if (droppedFile) setFile(droppedFile)
    }

    const handleUpload = async () => {
        if (!file) return
        setUploading(true); setError(''); setResult(null); setProgress(0)
        try {
            const data = await uploadDataset(file, setProgress)
            setResult(data)
            setFile(null)
            await refresh()
            select(data.dataset_id)
        } catch (err) {
            setError(getErrorMessage(err, 'Upload failed. Please try again.'))
        } finally {
            setUploading(false)
        }
    }

    const getTypeClass = (type) => {
        const t = (type || '').toLowerCase()
        if (t === 'numeric')     return 'numeric'
        if (t === 'categorical') return 'categorical'
        if (t === 'datetime')    return 'datetime'
        return 'boolean'
    }

    return (
        <div style={{ position: 'relative' }}>
            <div className="bg-orb bg-orb-1" />

            <h1 className="page-title">Datasets</h1>
            <p className="page-subtitle">Upload a CSV or Excel file — or start instantly with a sample dataset</p>

            {/* ── Sample datasets ── */}
            {samples.length > 0 && (
                <div className="card" style={{ marginBottom: 'var(--space-xl)' }}>
                    <div style={{ fontSize: '0.72rem', fontWeight: 700, color: '#a6e6ff', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 'var(--space-md)' }}>
                        ⚡ No file handy? Try a sample dataset
                    </div>
                    <div className="sample-grid">
                        {samples.map((s) => (
                            <button type="button" key={s.key} className="sample-card" onClick={() => handleSample(s.key)} disabled={!!loadingSample}>
                                <span className="sample-card-title">
                                    {loadingSample === s.key ? 'Loading…' : s.title}
                                </span>
                                <span className="sample-card-desc">{s.description}</span>
                            </button>
                        ))}
                    </div>
                </div>
            )}

            {/* ── Your datasets ── */}
            {datasets.length > 0 && (
                <div className="card" style={{ marginBottom: 'var(--space-xl)' }}>
                    <div style={{ fontSize: '0.72rem', fontWeight: 700, color: '#c4c0ff', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 'var(--space-md)' }}>
                        🗂 Your datasets ({datasets.length})
                    </div>
                    <div className="dataset-list">
                        {datasets.map((ds) => (
                            <div key={ds.dataset_id} className={`dataset-row ${ds.dataset_id === selectedId ? 'selected' : ''}`}>
                                <div className="dataset-row-main">
                                    <div className="dataset-row-name">{ds.filename}</div>
                                    <div className="dataset-row-meta">
                                        {ds.rows != null && `${Number(ds.rows).toLocaleString()} rows · ${ds.columns} columns · `}
                                        {formatDate(ds.created_at)}
                                    </div>
                                </div>
                                <button type="button" className="btn btn-primary btn-sm" onClick={() => analyse(ds.dataset_id)}>Analyse</button>
                                <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleDelete(ds)} aria-label={`Delete ${ds.filename}`}>Delete</button>
                            </div>
                        ))}
                    </div>
                </div>
            )}

            <div style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 'var(--space-md)' }}>
                ⬆ Upload your own
            </div>

            {/* ── Upload Zone ── */}
            <div
                className={`upload-zone ${dragOver ? 'dragover' : ''}`}
                onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
                onDragLeave={() => setDragOver(false)}
                onDrop={handleDrop}
                onClick={() => fileInput.current?.click()}
            >
                <div className="upload-zone-icon">
                    {file ? '✅' : '☁️'}
                </div>
                <div className="upload-zone-title">
                    {file ? file.name : 'Drag & Drop your file here'}
                </div>
                <div className="upload-zone-sub">
                    {file
                        ? `${(file.size / 1024 / 1024).toFixed(2)} MB — click to change`
                        : 'or click to browse files'
                    }
                </div>
                <div className="upload-format-badge">
                    ✓ .csv &nbsp;·&nbsp; .xlsx &nbsp;·&nbsp; .xls
                </div>
                <input
                    ref={fileInput}
                    type="file"
                    accept=".csv,.xlsx,.xls"
                    style={{ display: 'none' }}
                    onChange={(e) => setFile(e.target.files[0])}
                />
            </div>

            {/* ── Upload Button ── */}
            {file && (
                <div style={{ marginTop: 'var(--space-lg)', display: 'flex', justifyContent: 'center' }}>
                    <button type="button"
                        className="btn btn-primary"
                        onClick={handleUpload}
                        disabled={uploading}
                        style={{ padding: '0.8rem 2.5rem', fontSize: '1rem' }}
                    >
                        {uploading ? (
                            <><div className="spinner" style={{ width: 18, height: 18 }} /> {progress < 100 ? `Uploading ${progress}%` : 'Validating & profiling…'}</>
                        ) : (
                            '🚀 Upload & Validate'
                        )}
                    </button>
                </div>
            )}

            {/* ── Error ── */}
            {error && (
                <div className="alert alert-error" style={{ marginTop: 'var(--space-lg)' }}>
                    ⚠ {error}
                </div>
            )}

            {/* ── Results ── */}
            {result && (
                <div style={{ marginTop: 'var(--space-xl)' }}>
                    {/* Success banner */}
                    <div className="alert alert-success" style={{ marginBottom: 'var(--space-lg)', padding: '1rem 1.5rem', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '1rem', flexWrap: 'wrap' }}>
                        <span>✅ <strong>{result.filename}</strong> uploaded and validated — it's now your active dataset.</span>
                        <Link to="/query" className="btn btn-primary btn-sm">Ask questions about it →</Link>
                    </div>

                    {/* Data Profile + Schema side by side */}
                    <div className="grid-2">
                        {/* Data Profile Card */}
                        <div className="card">
                            <h3 style={{
                                color: '#c4c0ff',
                                marginBottom: 'var(--space-lg)',
                                fontSize: '0.9rem',
                                fontWeight: 700,
                                textTransform: 'uppercase',
                                letterSpacing: '0.08em',
                                display: 'flex',
                                alignItems: 'center',
                                gap: '0.5rem'
                            }}>
                                📊 Data Profile
                            </h3>
                            <div className="profile-grid" style={{ marginBottom: 'var(--space-lg)' }}>
                                <span className="profile-key">Rows</span>
                                <span className="profile-value">{result.profile.rows?.toLocaleString()}</span>
                                <span className="profile-key">Columns</span>
                                <span className="profile-value">{result.profile.columns}</span>
                                <span className="profile-key">Duplicate Rows</span>
                                <span className="profile-value" style={{ color: result.profile.duplicate_rows > 0 ? 'var(--color-warning)' : 'var(--color-success)' }}>
                                    {result.profile.duplicate_rows}
                                </span>
                            </div>

                            <div style={{
                                fontSize: '0.72rem', fontWeight: 700, color: 'var(--color-text-muted)',
                                textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: '0.75rem'
                            }}>
                                Missing Values per Column
                            </div>
                            <div className="profile-grid">
                                {Object.entries(result.profile.missing_values || {}).map(([col, count]) => (
                                    <React.Fragment key={col}>
                                        <span className="profile-key">{col}</span>
                                        <span className="profile-value" style={{
                                            color: count > 0 ? 'var(--color-warning)' : 'var(--color-success)'
                                        }}>
                                            {count}
                                        </span>
                                    </React.Fragment>
                                ))}
                            </div>
                        </div>

                        {/* Schema Card */}
                        <div className="card">
                            <h3 style={{
                                color: '#a6e6ff',
                                marginBottom: 'var(--space-lg)',
                                fontSize: '0.9rem',
                                fontWeight: 700,
                                textTransform: 'uppercase',
                                letterSpacing: '0.08em',
                                display: 'flex',
                                alignItems: 'center',
                                gap: '0.5rem'
                            }}>
                                🔍 Schema
                            </h3>
                            {result.schema.columns.map((col) => (
                                <div key={col.name} className="schema-row">
                                    <span className="schema-name">{col.name}</span>
                                    <span className={`type-badge ${getTypeClass(col.semantic_type)}`}>
                                        {col.semantic_type}
                                    </span>
                                    <span className="schema-unique">{col.unique_count} unique</span>
                                </div>
                            ))}
                        </div>
                    </div>
                </div>
            )}
        </div>
    )
}

export default Upload
