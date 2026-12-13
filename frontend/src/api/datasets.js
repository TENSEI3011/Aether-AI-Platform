/**
 * Datasets API — Upload, list, inspect and manage datasets
 */

import axiosClient from './axiosClient'

export async function uploadDataset(file, onProgress) {
    const formData = new FormData()
    formData.append('file', file)
    const res = await axiosClient.post('/datasets/upload', formData, {
        onUploadProgress: (e) => {
            if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100))
        },
    })
    return res.data
}

export async function listDatasets() {
    const res = await axiosClient.get('/datasets/')
    return res.data
}

export async function deleteDataset(datasetId) {
    const res = await axiosClient.delete(`/datasets/${datasetId}`)
    return res.data
}

export async function getSchema(datasetId) {
    const res = await axiosClient.get(`/datasets/${datasetId}/schema`)
    return res.data
}

export async function getProfile(datasetId) {
    const res = await axiosClient.get(`/datasets/${datasetId}/profile`)
    return res.data
}

export async function getSuggestions(datasetId) {
    const res = await axiosClient.get(`/datasets/${datasetId}/suggestions`)
    return res.data.questions || []
}

export async function listSamples() {
    const res = await axiosClient.get('/datasets/samples')
    return res.data
}

export async function addSampleDataset(key) {
    const res = await axiosClient.post(`/datasets/samples/${key}`)
    return res.data
}
