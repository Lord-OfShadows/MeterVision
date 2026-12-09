import { useCallback, useEffect, useState } from 'react'
import { listNotifications, markAllRead, markRead } from '../api/notifications'
import type { Notification } from '../types/api'
import { Spinner } from '../components/Spinner'
import { useToast } from '../hooks/useToast'
export function Notifications() {
  const [rows, setRows] = useState<Notification[]>([])
  const [loading, setLoading] = useState(true)
  const { showToast } = useToast()
  const load = useCallback(async () => {
    setLoading(true)
    try {
      setRows(await listNotifications())
    } catch {
      showToast('Unable to load notifications', 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])
  useEffect(() => {
    load()
  }, [load])
  const read = async (id: string) => {
    try {
      await markRead(id, true)
      load()
    } catch {
      showToast('Unable to update notification', 'error')
    }
  }
  const all = async () => {
    try {
      await markAllRead()
      showToast('All notifications marked read', 'success')
      load()
    } catch {
      showToast('Unable to mark notifications', 'error')
    }
  }
  return (
    <div className="space-y-5">
      <div className="flex items-end justify-between">
        <div>
          <h2 className="text-2xl font-bold">Notifications</h2>
          <p className="text-sm text-slate-500">Operational alerts from the backend.</p>
        </div>
        <button onClick={all} className="rounded-lg border bg-white px-4 py-2 text-sm font-semibold">
          Mark all read
        </button>
      </div>
      <div className="space-y-3">
        {loading ? (
          <div className="rounded-xl border bg-white p-10">
            <Spinner className="mx-auto h-6 w-6" />
          </div>
        ) : rows.length === 0 ? (
          <div className="rounded-xl border bg-white p-10 text-center text-slate-400">No notifications.</div>
        ) : (
          rows.map((n) => (
            <div
              key={n.id}
              className={`rounded-xl border bg-white p-4 shadow-sm ${n.is_read ? '' : 'border-brand-200 bg-brand-50/30'}`}
            >
              <div className="flex items-start justify-between gap-4">
                <div>
                  <p className="font-semibold">{n.title}</p>
                  <p className="mt-1 text-sm text-slate-600">{n.message}</p>
                  <p className="mt-2 text-xs text-slate-400">
                    {n.notification_type} · {new Date(n.created_at).toLocaleString('en-IN')}
                  </p>
                </div>
                {!n.is_read && (
                  <button
                    onClick={() => read(n.id)}
                    className="shrink-0 rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    Mark read
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
