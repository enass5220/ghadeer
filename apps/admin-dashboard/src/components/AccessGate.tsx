import { type FormEvent, useState } from 'react'
import { UnauthorizedError, adminKey, api } from '../lib/api'

export default function AccessGate({ onUnlock, notice }: { onUnlock: () => void; notice?: string | null }) {
  const [key, setKey] = useState('')
  const [error, setError] = useState<string | null>(notice ?? null)
  const [checking, setChecking] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!key.trim()) return
    setChecking(true)
    setError(null)
    adminKey.set(key.trim())
    try {
      await api.model() // cheap admin call to validate the key
      onUnlock()
    } catch (err) {
      adminKey.clear()
      setError(err instanceof UnauthorizedError ? 'That access key was not accepted.' : `Cannot reach the API: ${(err as Error).message}`)
    } finally {
      setChecking(false)
    }
  }

  return (
    <div className="flex min-h-full items-center justify-center bg-slate-950 p-6">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl bg-slate-900 p-8 shadow-2xl ring-1 ring-slate-800">
        <div className="mb-6 flex items-center gap-3">
          <img src="/icon.svg" alt="" className="h-10 w-10" />
          <div>
            <h1 className="text-lg font-bold text-white">FloodGuard Command Center</h1>
            <p className="text-xs text-slate-400">Operators only</p>
          </div>
        </div>
        <label htmlFor="key" className="mb-1 block text-sm font-medium text-slate-300">
          Admin access key
        </label>
        <input
          id="key"
          type="password"
          autoComplete="current-password"
          autoFocus
          value={key}
          onChange={(e) => setKey(e.target.value)}
          className="mb-4 w-full rounded-lg bg-slate-800 px-3 py-2.5 text-white outline-none ring-1 ring-slate-700 focus:ring-2 focus:ring-blue-500"
        />
        {error && <p className="mb-4 rounded-lg bg-red-950 px-3 py-2 text-sm text-red-300">{error}</p>}
        <button
          disabled={checking || !key.trim()}
          className="w-full rounded-lg bg-blue-600 py-2.5 font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
        >
          {checking ? 'Checking…' : 'Unlock'}
        </button>
        <p className="mt-4 text-xs text-slate-500">The key is kept for this browser tab only and cleared when you close it.</p>
      </form>
    </div>
  )
}
