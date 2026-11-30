import { getToken, clearToken } from './auth'

export const BASE_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'


export async function apiFetch(path, options = {}) {

  const headers = {
    'Content-Type': 'application/json',
  }

  const token = getToken()
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  const response = await fetch(BASE_URL + path, {
    method: options.method ?? 'GET',
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  })

    if (response.status === 204) {
    return null
  }

  const data = await response.json().catch(() => null)

    if (!response.ok) {
    if (response.status === 401 && token) {
      clearToken()
      window.location.href = '/login'
    }

    // FastAPI validation errors (422) send detail as a list of {msg, loc, ...}
    const detail = Array.isArray(data?.detail)
      ? data.detail.map((d) => d.msg).join(', ')
      : data?.detail

    const error = new Error(detail || 'Something went wrong')
    error.status = response.status
    error.detail = detail
    throw error
  }


  return data

}

