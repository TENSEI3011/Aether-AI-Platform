/**
 * ============================================================
 * ChartRenderer — Renders charts based on backend recommendation
 * ============================================================
 * Supports: Bar, Line, Pie, and Table visualizations.
 * Uses Recharts library for chart rendering.
 *
 * IMPORTANT: Parent should pass a unique `key` prop to force
 * remount when data changes (prevents stale chart rendering).
 * ============================================================
 */

import React, { useEffect, useMemo, useState } from 'react'
import {
    BarChart, Bar, LineChart, Line, PieChart, Pie, Cell,
    XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts'

// Color palette for charts
const COLORS = ['#6c63ff', '#a855f7', '#3498db', '#2ecc71', '#f1c40f', '#e74c3c', '#1abc9c', '#e67e22']

const tooltipStyle = { background: '#1a1a2e', border: '1px solid #2a2a40', borderRadius: 8, color: '#e0e0e0' }

// Readable numbers: axis ticks "280K", tooltips "692,950.5", table cells trimmed
const compactNumber = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const fullNumber = new Intl.NumberFormat('en', { maximumFractionDigits: 2 })
const fmtAxis = (v) => (typeof v === 'number' && Math.abs(v) >= 1000 ? compactNumber.format(v) : v)
const fmtTooltip = (v) => (typeof v === 'number' ? fullNumber.format(v) : v)
const MIDNIGHT_ISO = /^(\d{4}-\d{2}-\d{2})T00:00:00(?:\.0+)?Z?$/

function fmtCell(v) {
    if (v === null || v === undefined || v === '') return '—'
    if (typeof v === 'number' && !Number.isInteger(v)) return String(Number(v.toFixed(4)))
    if (typeof v === 'string') {
        const m = MIDNIGHT_ISO.exec(v)
        if (m) return m[1]
    }
    return String(v)
}

// On phone-width screens a pie has no room for value labels outside the
// slices (they get clipped), so it fills the box and labels go inside.
const NARROW_SCREEN = '(max-width: 640px)'

function useNarrowScreen() {
    const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_SCREEN).matches)
    useEffect(() => {
        const query = window.matchMedia(NARROW_SCREEN)
        const update = () => setNarrow(query.matches)
        query.addEventListener('change', update)
        return () => query.removeEventListener('change', update)
    }, [])
    return narrow
}

const RADIAN = Math.PI / 180

// Value label drawn inside its slice; slices under 6% stay unlabelled (the tooltip has them)
function insidePieLabel({ cx, cy, midAngle, outerRadius, percent, value }) {
    if (percent < 0.06) return null
    const radius = outerRadius * 0.62
    return (
        <text x={cx + radius * Math.cos(-midAngle * RADIAN)} y={cy + radius * Math.sin(-midAngle * RADIAN)}
            fill="#fff" stroke="rgba(0, 0, 0, 0.55)" strokeWidth={3} paintOrder="stroke"
            fontSize={12} fontWeight={600} textAnchor="middle" dominantBaseline="central">
            {compactNumber.format(value)}
        </text>
    )
}

function ChartRenderer({ data, visualization }) {
    // Memoize data to avoid unnecessary re-renders from parent
    const chartData = useMemo(() => data, [data])
    const narrow = useNarrowScreen()

    if (!chartData || chartData.length === 0) {
        return <p style={{ color: 'var(--color-text-muted)' }}>No data to visualize.</p>
    }

    const { chart_type, x_axis, y_axis, reason } = visualization

    // ── Data Table ─────────────────────────────────────────
    if (chart_type === 'table' || !x_axis) {
        const columns = Object.keys(chartData[0] || {})
        return (
            <div className="chart-container">
                <h4 style={{ color: 'var(--color-text-secondary)', marginBottom: '1rem' }}>📊 Data Table</h4>
                <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)', marginBottom: '0.5rem' }}>{reason}</p>
                <div className="data-table-container">
                    <table className="data-table">
                        <thead>
                            <tr>{columns.map((col) => <th key={col}>{col}</th>)}</tr>
                        </thead>
                        <tbody>
                            {chartData.slice(0, 100).map((row, i) => (
                                <tr key={i}>
                                    {columns.map((col) => <td key={col}>{fmtCell(row[col])}</td>)}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            </div>
        )
    }

    // ── Bar Chart ──────────────────────────────────────────
    if (chart_type === 'bar') {
        return (
            <div className="chart-container">
                <h4 style={{ color: 'var(--color-text-secondary)', marginBottom: '1rem' }}>📊 Bar Chart</h4>
                <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)', marginBottom: '0.5rem' }}>{reason}</p>
                <ResponsiveContainer width="100%" height={400}>
                    <BarChart data={chartData}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2a40" />
                        <XAxis dataKey={x_axis} tick={{ fill: '#a0a0b0', fontSize: 12 }} />
                        <YAxis tick={{ fill: '#a0a0b0', fontSize: 12 }} tickFormatter={fmtAxis} />
                        <Tooltip contentStyle={tooltipStyle} formatter={fmtTooltip} />
                        <Legend />
                        <Bar dataKey={y_axis} fill="#6c63ff" radius={[4, 4, 0, 0]} />
                    </BarChart>
                </ResponsiveContainer>
            </div>
        )
    }

    // ── Line Chart ─────────────────────────────────────────
    if (chart_type === 'line') {
        return (
            <div className="chart-container">
                <h4 style={{ color: 'var(--color-text-secondary)', marginBottom: '1rem' }}>📈 Line Chart</h4>
                <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)', marginBottom: '0.5rem' }}>{reason}</p>
                <ResponsiveContainer width="100%" height={400}>
                    <LineChart data={chartData}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2a40" />
                        <XAxis dataKey={x_axis} tick={{ fill: '#a0a0b0', fontSize: 12 }} />
                        <YAxis tick={{ fill: '#a0a0b0', fontSize: 12 }} tickFormatter={fmtAxis} />
                        <Tooltip contentStyle={tooltipStyle} formatter={fmtTooltip} />
                        <Legend />
                        <Line type="monotone" dataKey={y_axis} stroke="#6c63ff" strokeWidth={2} dot={{ fill: '#6c63ff' }} />
                    </LineChart>
                </ResponsiveContainer>
            </div>
        )
    }

    // ── Pie Chart ──────────────────────────────────────────
    if (chart_type === 'pie') {
        const pieData = chartData.map((item) => ({
            name: String(item[x_axis]),
            value: Number(item[y_axis]) || 0,
        }))
        return (
            <div className="chart-container">
                <h4 style={{ color: 'var(--color-text-secondary)', marginBottom: '1rem' }}>🥧 Pie Chart</h4>
                <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)', marginBottom: '0.5rem' }}>{reason}</p>
                <ResponsiveContainer width="100%" height={400}>
                    <PieChart>
                        <Pie data={pieData} dataKey="value" nameKey="name" cx="50%" cy="50%"
                            outerRadius={narrow ? '90%' : 150} labelLine={!narrow}
                            label={narrow ? insidePieLabel : ({ value }) => compactNumber.format(value)}>
                            {pieData.map((_, i) => (
                                <Cell key={i} fill={COLORS[i % COLORS.length]} />
                            ))}
                        </Pie>
                        <Tooltip contentStyle={tooltipStyle} formatter={fmtTooltip} />
                        <Legend />
                    </PieChart>
                </ResponsiveContainer>
            </div>
        )
    }

    return <p>Unsupported chart type: {chart_type}</p>
}

export default ChartRenderer
