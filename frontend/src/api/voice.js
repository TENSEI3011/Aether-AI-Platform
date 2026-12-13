/**
 * Voice API — Transcribe audio and synthesize speech
 */

import axiosClient from './axiosClient'

export async function transcribeAudio(audioBlob, mimeType = audioBlob?.type || 'audio/webm') {
    // Infer the file extension from the MIME type (ignoring ";codecs=…") so the
    // backend picks the right decoder. Safari records audio/mp4, Chrome audio/webm,
    // Firefox audio/ogg.
    const extMap = {
        'audio/webm': 'webm',
        'audio/wav': 'wav',
        'audio/x-wav': 'wav',
        'audio/ogg': 'ogg',
        'audio/mp3': 'mp3',
        'audio/mpeg': 'mp3',
        'audio/mp4': 'mp4',
        'audio/aac': 'aac',
        'audio/x-m4a': 'm4a',
    }
    const baseType = String(mimeType || '').split(';')[0].trim().toLowerCase()
    const ext = extMap[baseType] || 'webm'
    const formData = new FormData()
    formData.append('audio', audioBlob, `recording.${ext}`)
    // Clear the global JSON Content-Type so axios can auto-set multipart/form-data
    const res = await axiosClient.post('/voice/transcribe', formData, {
        headers: { 'Content-Type': undefined },
    })
    return res.data
}

export async function synthesizeSpeech(text) {
    const res = await axiosClient.post('/voice/synthesize', { text })
    return res.data
}
