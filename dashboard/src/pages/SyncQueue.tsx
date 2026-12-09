import { useCallback, useEffect, useState } from 'react'
import { getPendingSync, retryFailedSync, markSynced, markFailed } from '../api/sync'
import { extractErrorMessage } from '../api/client'
import type { SyncQueueItem } from '../types/api'
import { Spinner } from '../components/Spinner'
import { useToast } from '../hooks/useToast'
import { useAuth } from '../hooks/useAuth'
import { isAdmin } from '../auth/roles'

export function SyncQueue() {
  const [rows, setRows] = useState<SyncQueueItem[]>([])
  const [loading, setLoading] = useState(true)
  const { showToast } = useToast()
  const { user } = useAuth()
  const admin = isAdmin(user?.role)
  const load = useCallback(async () => {
    setLoading(true)
    try {
      setRows(await getPendingSync())
    } catch (e) {
      showToast(extractErrorMessage(e, 'Unable to load sync queue'), 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])
  useEffect(() => {
    load()
  }, [load])
  const action = async (fn: () => Promise<unknown>, msg: string) => {
    try {
      await fn()
      showToast(msg, 'success')
      load()
    } catch (e) {
      showToast(extractErrorMessage(e, 'Sync action failed'), 'error')
    }
  }
  const cols = ['ID', 'Reading', 'Device', 'Status', 'Retries', 'Last error', 'Created', ...(admin ? ['Actions'] : [])]
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold">Sync Queue</h2>
          <p className="text-sm text-slate-500">
            Offline readings received from field devices.{!admin && ' (Read-only for LCR reviewers.)'}
          </p>
        </div>
        {admin && (
          <button
            onClick={() => action(retryFailedSync, 'Retry requested')}
            className="rounded-lg border bg-white px-4 py-2 text-sm font-semibold"
          >
            Retry failed
          </button>
        )}
      </div>
      <div className="overflow-x-auto rounded-xl border bg-white shadow-sm">
        <table className="min-w-[900px] w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
            <tr>
              {cols.map((x) => (
                <th key={x} className="px-4 py-3">
                  {x}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {loading ? (
              <tr>
                <td colSpan={cols.length} className="p-10 text-center">
                  <Spinner className="mx-auto h-6 w-6" />
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={cols.length} className="p-10 text-center text-emerald-600">
                  No pending sync records.
                </td>
              </tr>
            ) : (
              rows.map((s) => (
                <tr key={s.id}>
                  <td className="px-4 py-3 font-mono text-xs">{s.id.slice(0, 8)}…</td>
                  <td className="px-4 py-3">{s.reading_id.slice(0, 10)}…</td>
                  <td className="px-4 py-3">{s.device_id || '—'}</td>
                  <td className="px-4 py-3">{s.status}</td>
                  <td className="px-4 py-3">{s.retry_count}</td>
                  <td className="px-4 py-3 text-xs text-rose-600">{s.last_error || '—'}</td>
                  <td className="px-4 py-3 text-xs text-slate-500">{new Date(s.created_at).toLocaleString('en-IN')}</td>
                  {admin && (
                    <td className="px-4 py-3">
                      <div className="flex gap-2">
                        <button
                          onClick={() => action(() => markSynced(s.id), 'Marked synced')}
                          className="rounded bg-emerald-600 px-2.5 py-1.5 text-xs font-semibold text-white"
                        >
                          Synced
                        </button>
                        <button
                          onClick={() => action(() => markFailed(s.id), 'Marked failed')}
                          className="rounded bg-rose-600 px-2.5 py-1.5 text-xs font-semibold text-white"
                        >
                          Failed
                        </button>
                      </div>
                    </td>
                  )}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
