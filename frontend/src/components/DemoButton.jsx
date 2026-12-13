/**
 * DemoButton — one-click access with a temporary guest account
 * pre-loaded with a sample dataset. Lands the visitor straight
 * on the "Ask AI" page.
 */

import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import { getErrorMessage } from '../api/axiosClient'

function DemoButton({ onError }) {
    const { demo } = useAuth()
    const navigate = useNavigate()
    const [loading, setLoading] = useState(false)

    const handleClick = async () => {
        setLoading(true)
        onError?.('')
        try {
            await demo()
            navigate('/query?welcome=1')
        } catch (err) {
            onError?.(getErrorMessage(err, 'Could not start the demo. Please try again.'))
        } finally {
            setLoading(false)
        }
    }

    return (
        <>
            <button type="button" className="demo-cta" onClick={handleClick} disabled={loading}>
                {loading ? (
                    <><div className="spinner" style={{ width: 18, height: 18 }} /> Preparing your demo workspace…</>
                ) : (
                    <>⚡ Try the live demo — no sign-up</>
                )}
            </button>
            <p className="demo-cta-note">Loads a sample sales dataset. Guest data is deleted after 24 hours.</p>
        </>
    )
}

export default DemoButton
