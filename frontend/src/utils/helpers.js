/**
 * Frontend Utility Helpers
 */

/**
 * Format a date string to a readable format
 */
export function formatDate(dateStr) {
    if (!dateStr) return '—'
    const date = new Date(dateStr)
    return date.toLocaleDateString('en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    })
}

/**
 * Truncate text with ellipsis
 */
export function truncate(text, maxLength = 100) {
    if (!text) return ''
    return text.length > maxLength ? text.slice(0, maxLength) + '...' : text
}

const MIDNIGHT_ISO = /^(\d{4}-\d{2}-\d{2})T00:00:00(?:\.0+)?Z?$/
const numberFormat = new Intl.NumberFormat('en', { maximumFractionDigits: 2 })

/**
 * Format a table cell: trims float noise (0.070990156 → 0.071),
 * shows midnight timestamps as plain dates, and '—' for empty values.
 */
export function formatCell(value) {
    if (value === null || value === undefined || value === '') return '—'
    if (typeof value === 'number') {
        if (Number.isInteger(value)) return String(value)
        return Math.abs(value) >= 1 ? numberFormat.format(value) : String(Number(value.toPrecision(3)))
    }
    if (typeof value === 'string') {
        const m = MIDNIGHT_ISO.exec(value)
        if (m) return m[1]
    }
    return String(value)
}

/** Format a number with thousands separators (692950.5 → "692,950.5"). */
export function formatNumber(value) {
    return typeof value === 'number' ? numberFormat.format(value) : formatCell(value)
}

const METHOD_LABELS = {
    isolation_forest: 'Isolation Forest',
    zscore: 'Z-score',
    kmeans: 'K-Means',
    'kmeans+pca': 'K-Means + PCA',
    linear_trend: 'Linear trend',
    prophet: 'Prophet',
}

/** Human-readable name for an ML method id returned by the API. */
export function formatMethod(method) {
    if (!method) return '—'
    return METHOD_LABELS[String(method).toLowerCase()] || String(method).replace(/_/g, ' ')
}
