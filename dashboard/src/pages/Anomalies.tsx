import { useCallback, useEffect, useState } from 'react'
import { listAnomalies, updateAnomaly } from '../api/anomalies'
import type { Anomaly } from '../types/api'
import { Spinner } from '../components/Spinner'
import { useToast } from '../hooks/useToast'
export function Anomalies() {
  const [rows, setRows] = useState<Anomaly[]>([])
  const [loading, setLoading] = useState(true)
  const { showToast } = useToast()
  const load = useCallback(async () => {
    setLoading(true)
    try {
      setRows(await listAnomalies())
    } catch {
      showToast('Unable to load anomalies', 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])
  useEffect(() => {
    load()
  }, [load])
  const resolve = async (id: string) => {
    try {
      await updateAnomaly(id, { status: 'resolved' })
      showToast('Anomaly resolved', 'success')
      load()
    } catch {
      showToast('Unable to update anomaly', 'error')
    }
  }
  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-bold">Anomalies</h2>
        <p className="text-sm text-slate-500">Review suspicious meter readings flagged by the backend.</p>
      </div>
      <div className="overflow-hidden rounded-xl border bg-white shadow-sm overflow-x-auto">
        <table className="min-w-[800px] w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
            <tr>
              {['Anomaly', 'Reading', 'Reason', 'Severity', 'Status', 'Created', 'Action'].map((x) => (
                <th key={x} className="px-4 py-3">
                  {x}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {loading ? (
              <tr>
                <td colSpan={7} className="p-10 text-center">
                  <Spinner className="mx-auto h-6 w-6" />
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={7} className="p-10 text-center text-slate-400">
                  No anomalies.
                </td>
              </tr>
            ) : (
              rows.map((a) => (
                <tr key={a.id}>
                  <td className="px-4 py-3 font-mono text-xs">{a.id.slice(0, 8)}…</td>
                  <td className="px-4 py-3">{a.reading_id.slice(0, 10)}…</td>
                  <td className="px-4 py-3">{a.reason}</td>
                  <td className="px-4 py-3 font-medium">{a.severity}</td>
                  <td className="px-4 py-3">{a.status}</td>
                  <td className="px-4 py-3 text-xs text-slate-500">{new Date(a.created_at).toLocaleString('en-IN')}</td>
                  <td className="px-4 py-3">
                    {a.status === 'pending' && (
                      <button
                        onClick={() => resolve(a.id)}
                        className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white"
                      >
                        Resolve
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
