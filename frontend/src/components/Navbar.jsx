/**
 * ============================================================
 * Navbar — Aether AI glassmorphic sticky navigation bar
 * ============================================================
 * Collapses into a menu button on small screens.
 * ============================================================
 */

import React, { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'

const LINKS = [
    ['/dashboard', 'Dashboard'],
    ['/upload', 'Datasets'],
    ['/query', 'Ask AI'],
    ['/anomalies', 'Anomalies'],
    ['/cluster', 'Clustering'],
    ['/forecast', 'Forecast'],
    ['/history', 'History'],
]

function Navbar() {
    const { user, logout } = useAuth()
    const location = useLocation()
    const navigate = useNavigate()
    const [open, setOpen] = useState(false)

    // Close the mobile menu whenever the route changes
    useEffect(() => { setOpen(false) }, [location.pathname])

    const isActive = (path) => (location.pathname === path ? 'active' : '')

    const handleLogout = () => {
        logout()
        navigate('/login')
    }

    return (
        <nav className={`navbar ${open ? 'navbar-open' : ''}`}>
            {/* Brand */}
            <Link to={user ? '/dashboard' : '/login'} className="navbar-brand">
                ✦ Aether AI
            </Link>

            {user ? (
                <>
                    <button type="button"
                        className="navbar-toggle"
                        aria-label={open ? 'Close menu' : 'Open menu'}
                        aria-expanded={open}
                        onClick={() => setOpen((v) => !v)}
                    >
                        {open ? '✕' : '☰'}
                    </button>
                    <div className="navbar-menu">
                        {/* Nav links */}
                        <div className="navbar-links">
                            {LINKS.map(([path, label]) => (
                                <Link key={path} to={path} className={isActive(path)}>{label}</Link>
                            ))}
                        </div>

                        {/* User chip */}
                        <div className="navbar-user-chip" title={user.is_guest ? 'Temporary demo account (deleted after 24h)' : user.email}>
                            <div className="navbar-avatar">
                                {user.is_guest ? 'G' : user.username?.charAt(0) || 'U'}
                            </div>
                            <span style={{ fontSize: '0.8rem' }}>{user.is_guest ? 'Guest' : user.username}</span>
                            {user.is_guest && <span className="guest-badge">demo</span>}
                        </div>

                        {/* Logout */}
                        <button type="button" className="navbar-logout" onClick={handleLogout}>
                            {user.is_guest ? 'Exit demo' : 'Logout'}
                        </button>
                    </div>
                </>
            ) : (
                <div className="navbar-links">
                    <Link to="/login"    className={isActive('/login')}>Login</Link>
                    <Link to="/register" className={isActive('/register')}>Register</Link>
                </div>
            )}
        </nav>
    )
}

export default Navbar
