/**
 * ErrorBoundary — keeps a rendering error on one page from
 * blanking the whole app, and offers a way back.
 */

import React from 'react'

class ErrorBoundary extends React.Component {
    constructor(props) {
        super(props)
        this.state = { error: null }
    }

    static getDerivedStateFromError(error) {
        return { error }
    }

    componentDidCatch(error, info) {
        console.error('UI error:', error, info?.componentStack)
    }

    componentDidUpdate(prevProps) {
        // Reset when the user navigates to another page
        if (prevProps.resetKey !== this.props.resetKey && this.state.error) {
            this.setState({ error: null })
        }
    }

    render() {
        if (this.state.error) {
            return (
                <div className="card" style={{ maxWidth: 560, margin: '4rem auto', textAlign: 'center' }}>
                    <div style={{ fontSize: '2rem', marginBottom: '0.75rem' }}>⚠️</div>
                    <h2 style={{ marginBottom: '0.5rem' }}>Something went wrong on this page</h2>
                    <p style={{ color: 'var(--color-text-muted)', marginBottom: '1.25rem' }}>
                        The rest of the app still works. Try reloading, or go back to the dashboard.
                    </p>
                    <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'center' }}>
                        <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>Reload</button>
                        <a className="btn btn-secondary" href="/dashboard">Dashboard</a>
                    </div>
                </div>
            )
        }
        return this.props.children
    }
}

export default ErrorBoundary
