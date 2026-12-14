/**
 * ============================================================
 * Query Page — Ask questions about a dataset in plain English
 * ============================================================
 *   - Dataset picker (no more typing dataset IDs)
 *   - Suggested questions for the selected dataset
 *   - AI engine status (Groq / Gemini model or rule-based fallback)
 *   - Voice input, chart override, pin to dashboard
 *   - Conversation memory with a "new conversation" reset
 * ============================================================
 */

import React, { useState, useCallback, useEffect } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { askQuery, clearConversation } from '../api/queries'
import { getSuggestions } from '../api/datasets'
import { getErrorMessage } from '../api/axiosClient'
import ChartRenderer from '../components/ChartRenderer'
import InsightDisplay from '../components/InsightDisplay'
import VoiceRecorder from '../components/VoiceRecorder'
import DatasetPicker from '../components/DatasetPicker'
import { useDashboard } from '../hooks/useDashboard'
import { useDatasets } from '../hooks/useDatasets'

const CHART_OPTIONS = [
    { value: 'auto',  label: '🔄 Auto (AI selects)' },
    { value: 'bar',   label: '📊 Bar Chart' },
    { value: 'line',  label: '📈 Line Chart' },
    { value: 'pie',   label: '🥧 Pie Chart' },
    { value: 'table', label: '📋 Data Table' },
]

const SECTION_LABEL = {
    fontSize: '0.72rem', fontWeight: 700, textTransform: 'uppercase',
    letterSpacing: '0.08em', marginBottom: '0.5rem',
}

const PROVIDER_NAMES = { groq: 'Groq', gemini: 'Gemini' }

function EnginePill({ engine, provider }) {
    if (!engine) return null
    const fallback = engine.startsWith('keyword-stub')
    const model = engine.replace(/ \(.*\)$/, '')
    const vendor = PROVIDER_NAMES[provider] || (model.startsWith('gemini') ? 'Gemini' : 'AI')
    const label = fallback ? 'Rule-based engine (AI fallback)' : `${vendor} · ${model}`
    const extra = engine.includes('(cached)') ? ' · cached' : engine.includes('self-corrected') ? ' · self-corrected' : ''
    return (
        <span className={`engine-pill ${fallback ? 'fallback' : ''}`} title={engine}>
            <span className="dot" /> {label}{extra}
        </span>
    )
}

function Query() {
    const { selectedId, selected } = useDatasets()
    const [searchParams, setSearchParams] = useSearchParams()
    // "Ask again" on the History page links here with ?q=<question>
    const [query, setQuery]                   = useState(() => searchParams.get('q') || '')
    const [graphType, setGraphType]           = useState('auto')
    const [loading, setLoading]               = useState(false)
    const [result, setResult]                 = useState(null)
    const [error, setError]                   = useState('')
    const [failedCode, setFailedCode]         = useState('')
    const [addedToDashboard, setAddedToDashboard] = useState(false)
    const [queryKey, setQueryKey]             = useState(0)
    const [suggestions, setSuggestions]       = useState([])
    const [notice, setNotice]                 = useState('')
    const showWelcome = searchParams.get('welcome') === '1'

    const { addPanel } = useDashboard()

    // Drop ?q= from the URL once it has pre-filled the input
    useEffect(() => {
        if (!searchParams.has('q')) return
        const next = new URLSearchParams(searchParams)
        next.delete('q')
        setSearchParams(next, { replace: true })
    }, [searchParams, setSearchParams])

    // Load suggested questions whenever the dataset changes
    useEffect(() => {
        let cancelled = false
        setSuggestions([])
        setResult(null)
        setError('')
        if (!selectedId) return undefined
        getSuggestions(selectedId)
            .then((qs) => { if (!cancelled) setSuggestions(qs) })
            .catch(() => {})
        return () => { cancelled = true }
    }, [selectedId])

    const runQuery = useCallback(async (text) => {
        const question = (text ?? query).trim()
        if (!selectedId || !question) return
        setQuery(question)
        setResult(null); setError(''); setFailedCode(''); setNotice(''); setAddedToDashboard(false); setLoading(true)
        try {
            const data = await askQuery(selectedId, question, graphType)
            if (data.success) {
                setResult(data)
                setQueryKey((prev) => prev + 1)
            } else {
                setError(data.errors?.join(' · ') || 'The AI could not answer that question. Try rephrasing it.')
                setFailedCode(data.generated_code || '')
            }
        } catch (err) {
            setError(getErrorMessage(err, 'Failed to process query'))
        } finally {
            setLoading(false)
        }
    }, [selectedId, query, graphType])

    const handleSubmit = (e) => {
        e?.preventDefault()
        runQuery()
    }

    const handleTranscript = useCallback((transcript) => {
        setQuery(transcript)
    }, [])

    const handleNewConversation = async () => {
        if (!selectedId) return
        try {
            await clearConversation(selectedId)
            setResult(null)
            setNotice('Started a new conversation — follow-up context cleared.')
        } catch (err) {
            setError(getErrorMessage(err))
        }
    }

    const handleAddToDashboard = useCallback(() => {
        if (!result) return
        addPanel({
            query: result.query,
            data: result.result?.data,
            visualization: result.visualization,
            insights: result.insights,
            generatedCode: result.generated_code,
        })
        setAddedToDashboard(true)
    }, [result, addPanel])

    const dismissWelcome = () => {
        const next = new URLSearchParams(searchParams)
        next.delete('welcome')
        setSearchParams(next, { replace: true })
    }

    return (
        <div style={{ position: 'relative' }}>
            <div className="bg-orb bg-orb-1" />
            <div className="bg-orb bg-orb-2" />

            <h1 className="page-title">Ask Your Data</h1>
            <p className="page-subtitle">
                Type a question in plain English — the AI writes the analysis code, validates it in a sandbox and charts the answer
            </p>

            {showWelcome && (
                <div className="alert alert-success" style={{ marginBottom: 'var(--space-lg)', display: 'flex', justifyContent: 'space-between', gap: '1rem', alignItems: 'flex-start' }}>
                    <span>
                        👋 <strong>Welcome to the demo!</strong> A sample retail sales dataset is loaded.
                        Click a suggested question below, or explore <Link to="/forecast">Forecast</Link>,{' '}
                        <Link to="/anomalies">Anomalies</Link> and <Link to="/cluster">Clustering</Link>.
                    </span>
                    <button type="button" className="btn-icon" onClick={dismissWelcome} aria-label="Dismiss">✕</button>
                </div>
            )}

            {/* ── Query Input Card ── */}
            <div className="card query-form-card">
                <div className="grid-2" style={{ marginBottom: 'var(--space-lg)' }}>
                    <DatasetPicker />
                    <div className="input-group" style={{ marginBottom: 0 }}>
                        <label htmlFor="chart-type">Chart Type</label>
                        <select
                            id="chart-type"
                            className="input-field"
                            value={graphType}
                            onChange={(e) => setGraphType(e.target.value)}
                        >
                            {CHART_OPTIONS.map((opt) => (
                                <option key={opt.value} value={opt.value}>{opt.label}</option>
                            ))}
                        </select>
                    </div>
                </div>

                <form onSubmit={handleSubmit}>
                    <label htmlFor="nl-query" style={{ ...SECTION_LABEL, display: 'block', color: 'var(--color-text-muted)' }}>
                        Natural Language Query
                    </label>
                    <div className="query-input-row">
                        <input
                            id="nl-query"
                            className="input-field"
                            type="text"
                            value={query}
                            maxLength={500}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder={selected ? `e.g. ${suggestions[0] || 'Show average sales by region'}` : 'Select or upload a dataset first'}
                            disabled={loading || !selectedId}
                        />
                        <VoiceRecorder onTranscript={handleTranscript} />
                        <button
                            className="btn btn-primary"
                            type="submit"
                            disabled={loading || !query.trim() || !selectedId}
                            style={{ flexShrink: 0, padding: '0 1.5rem', height: '46px' }}
                        >
                            {loading ? (
                                <><div className="spinner" style={{ width: 16, height: 16 }} /> Analysing...</>
                            ) : (
                                '✦ Analyse'
                            )}
                        </button>
                    </div>
                </form>

                {suggestions.length > 0 && (
                    <div className="chip-row" aria-label="Suggested questions">
                        {suggestions.map((s) => (
                            <button key={s} type="button" className="chip" disabled={loading} onClick={() => runQuery(s)}>
                                {s}
                            </button>
                        ))}
                    </div>
                )}
            </div>

            {/* ── Loading ── */}
            {loading && (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '1rem', padding: '2rem' }}>
                    <div className="spinner" />
                    <span style={{ color: 'var(--color-text-muted)', fontSize: '0.9rem' }}>
                        Generating code → validating in sandbox → executing → charting…
                    </span>
                </div>
            )}

            {notice && !loading && (
                <div className="alert alert-info" style={{ marginTop: 'var(--space-md)' }}>{notice}</div>
            )}

            {/* ── Error ── */}
            {error && (
                <div className="alert alert-error" style={{ marginTop: 'var(--space-md)' }}>
                    ⚠ {error}
                    {failedCode && (
                        <code className="code-block" style={{ display: 'block', marginTop: '0.75rem' }}>{failedCode}</code>
                    )}
                </div>
            )}

            {/* ── Results: 3-column layout ── */}
            {result && (
                <div style={{ marginTop: 'var(--space-lg)' }}>
                    <div style={{
                        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                        marginBottom: 'var(--space-md)', flexWrap: 'wrap', gap: '0.75rem'
                    }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
                            <h2 style={{ fontSize: '1rem', fontWeight: 600, color: 'var(--color-text-secondary)', margin: 0 }}>
                                ✦ AI Analysis Results
                            </h2>
                            <EnginePill engine={result.engine} provider={result.provider} />
                            <span style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)' }}>
                                {result.result?.row_count?.toLocaleString()} rows
                                {result.elapsed_ms != null && ` · ${(result.elapsed_ms / 1000).toFixed(1)}s`}
                                {result.retries > 1 && ` · fixed itself after ${result.retries - 1} retr${result.retries > 2 ? 'ies' : 'y'}`}
                            </span>
                        </div>
                        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                            <button type="button" className="btn btn-secondary btn-sm" onClick={handleNewConversation} title="Forget previous questions (follow-up context)">
                                ↺ New conversation
                            </button>
                            <button type="button"
                                className={`btn btn-sm ${addedToDashboard ? 'btn-secondary' : 'btn-primary'}`}
                                onClick={handleAddToDashboard}
                                disabled={addedToDashboard}
                            >
                                {addedToDashboard ? '✓ Pinned to Dashboard' : '📌 Add to Dashboard'}
                            </button>
                            {addedToDashboard && (
                                <Link to="/dashboard" className="btn btn-primary btn-sm">
                                    📊 View Dashboard
                                </Link>
                            )}
                        </div>
                    </div>

                    <div className="query-results-grid">
                        {/* Col 1: Code + Explanation */}
                        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-md)' }}>
                            <div>
                                <div style={{ ...SECTION_LABEL, color: '#c4c0ff' }}>🤖 Generated Code</div>
                                <code className="code-block">{result.generated_code}</code>
                            </div>
                            {result.explanation && (
                                <div>
                                    <div style={{ ...SECTION_LABEL, color: 'var(--color-text-muted)' }}>Explanation</div>
                                    <p style={{ fontSize: '0.85rem', color: 'var(--color-text-secondary)', lineHeight: 1.6 }}>
                                        {result.explanation}
                                    </p>
                                </div>
                            )}
                            {result.validation_warnings?.length > 0 && (
                                <div className="alert alert-info" style={{ margin: 0 }}>
                                    ⚠ {result.validation_warnings.join(', ')}
                                </div>
                            )}
                        </div>

                        {/* Col 2: Chart */}
                        {result.result?.data && result.visualization ? (
                            <ChartRenderer
                                key={`chart-${queryKey}`}
                                data={result.result.data}
                                visualization={result.visualization}
                            />
                        ) : (
                            <div className="card" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                <p style={{ color: 'var(--color-text-muted)' }}>No chart data available</p>
                            </div>
                        )}

                        {/* Col 3: Insights */}
                        {result.insights ? (
                            <div className="card">
                                <div style={{ ...SECTION_LABEL, color: '#a6e6ff', marginBottom: 'var(--space-md)' }}>
                                    💡 AI Insights
                                </div>
                                <InsightDisplay insights={result.insights} />
                            </div>
                        ) : (
                            <div />
                        )}
                    </div>
                </div>
            )}
        </div>
    )
}

export default Query
