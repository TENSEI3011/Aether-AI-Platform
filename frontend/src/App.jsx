/**
 * ============================================================
 * App.jsx — Root component with routing and providers
 * ============================================================
 * Wraps the app in Auth, Dataset and Dashboard providers.
 * ============================================================
 */

import React, { Suspense, lazy } from 'react'
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom'
import { AuthProvider } from './context/AuthContext'
import { DatasetProvider } from './context/DatasetContext'
import { DashboardProvider } from './context/DashboardContext'
import ProtectedRoute from './components/ProtectedRoute'
import ErrorBoundary from './components/ErrorBoundary'
import Navbar from './components/Navbar'
import Login from './pages/Login'
import Register from './pages/Register'

// Signed-in pages are code-split so the login screen (and the demo
// button) load quickly; charting code is fetched only when needed.
const Dashboard  = lazy(() => import('./pages/Dashboard'))
const Upload     = lazy(() => import('./pages/Upload'))
const Query      = lazy(() => import('./pages/Query'))
const History    = lazy(() => import('./pages/History'))
const Anomalies  = lazy(() => import('./pages/Anomalies'))
const Clustering = lazy(() => import('./pages/Clustering'))
const Forecast   = lazy(() => import('./pages/Forecast'))

function PageFallback() {
    return (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '4rem' }}>
            <div className="spinner" style={{ width: 32, height: 32 }} />
        </div>
    )
}

const PROTECTED_ROUTES = [
    ['/dashboard', Dashboard],
    ['/upload', Upload],
    ['/query', Query],
    ['/history', History],
    ['/anomalies', Anomalies],
    ['/cluster', Clustering],
    ['/forecast', Forecast],
]

function AppRoutes() {
    const location = useLocation()
    return (
        <div className="app-container">
            <Navbar />
            <main className="main-content">
                <ErrorBoundary resetKey={location.pathname}>
                    <Suspense fallback={<PageFallback />}>
                    <Routes>
                        {/* Public routes */}
                        <Route path="/login" element={<Login />} />
                        <Route path="/register" element={<Register />} />

                        {/* Protected routes — require JWT */}
                        {PROTECTED_ROUTES.map(([path, Page]) => (
                            <Route key={path} path={path} element={<ProtectedRoute><Page /></ProtectedRoute>} />
                        ))}

                        {/* Default redirect */}
                        <Route path="*" element={<Navigate to="/dashboard" replace />} />
                    </Routes>
                    </Suspense>
                </ErrorBoundary>
            </main>
        </div>
    )
}

function App() {
    return (
        <AuthProvider>
            <DatasetProvider>
                <DashboardProvider>
                    <BrowserRouter>
                        <AppRoutes />
                    </BrowserRouter>
                </DashboardProvider>
            </DatasetProvider>
        </AuthProvider>
    )
}

export default App
