/**
 * ============================================================
 * InsightDisplay — Shows automated textual insights
 * ============================================================
 * Renders summary text and highlighted key findings.
 * ============================================================
 */

import React from 'react'

// The AI summary is a few "• ..." bullets separated by newlines (sometimes all
// on one line). Split it so each bullet gets its own line instead of running
// together in one paragraph.
function summaryLines(summary) {
    const text = String(summary ?? '').trim()
    const separator = text.startsWith('•') ? /\n+|\s+(?=•\s)/ : /\n+/
    return text.split(separator).map(line => line.trim()).filter(Boolean)
}

function InsightDisplay({ insights }) {
    if (!insights) return null
    const lines = summaryLines(insights.summary)

    return (
        <div className="insight-panel">
            <h4>💡 Insights</h4>
            <div style={{ marginBottom: 'var(--space-md)', fontSize: 'var(--font-size-sm)' }}>
                {lines.map((line, index) => (
                    <p key={index} style={{ margin: index ? '6px 0 0' : 0 }}>{line}</p>
                ))}
            </div>
            {insights.highlights && insights.highlights.length > 0 && (
                <div>
                    {insights.highlights.map((highlight, index) => (
                        <div key={index} className="insight-highlight">
                            {highlight}
                        </div>
                    ))}
                </div>
            )}
        </div>
    )
}

export default InsightDisplay
