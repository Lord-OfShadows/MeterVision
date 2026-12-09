import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getPage } from '../api/client'
import { markAllRead, markRead, NOTIFICATIONS_CHANGED, unreadCount } from '../api/notifications'
import type { Notification } from '../types/api'
import { BellIcon } from './icons'

const POLL_MS = 30_000
const PREVIEW_SIZE = 5

/** Bell in the top bar: unread badge, kept fresh by polling, plus a dropdown of the latest unread notifications. */
export function NotificationBell() {
  const [count, setCount] = useState(0)
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<Notification[] | null>(null)

  const refreshCount = useCallback(async () => {
    try {
      setCount(await unreadCount())
    } catch {
      /* keep the last known count */
    }
  }, [])

  useEffect(() => {
    refreshCount()
    const timer = window.setInterval(refreshCount, POLL_MS)
    window.addEventListener('focus', refreshCount)
    window.addEventListener(NOTIFICATIONS_CHANGED, refreshCount)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', refreshCount)
      window.removeEventListener(NOTIFICATIONS_CHANGED, refreshCount)
    }
  }, [refreshCount])

  const toggle = async () => {
    if (open) {
      setOpen(false)
      return
    }
    setOpen(true)
    setItems(null)
    try {
      const page = await getPage<Notification>('/notifications/', { unread_only: true, page_size: PREVIEW_SIZE })
      setItems(page.rows)
      setCount(page.total)
    } catch {
      setItems([])
    }
  }

  const readOne = async (id: string) => {
    try {
      await markRead(id)
    } catch {
      return
    }
    setItems((rows) => rows?.filter((n) => n.id !== id) ?? null)
    setCount((c) => Math.max(0, c - 1))
  }

  const readAll = async () => {
    try {
      await markAllRead()
    } catch {
      return
    }
    setItems([])
    setCount(0)
  }

  return (
    <div className="relative">
      <button
        onClick={toggle}
        aria-label={count ? `${count} unread notifications` : 'Notifications'}
        className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-50 hover:text-slate-700"
      >
        <BellIcon className="h-5 w-5" />
        {count > 0 && (
          <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-semibold leading-none text-white">
            {count > 99 ? '99+' : count}
          </span>
        )}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-20 mt-2 w-80 rounded-xl border bg-white shadow-panel">
            <div className="flex items-center justify-between border-b px-4 py-3">
              <p className="text-sm font-semibold">Notifications</p>
              {count > 0 && (
                <button onClick={readAll} className="text-xs font-semibold text-brand-600 hover:underline">
                  Mark all read
                </button>
              )}
            </div>
            <div className="max-h-80 overflow-y-auto thin-scroll">
              {items === null ? (
                <p className="px-4 py-6 text-center text-sm text-slate-400">Loading…</p>
              ) : items.length === 0 ? (
                <p className="px-4 py-6 text-center text-sm text-slate-400">You're all caught up.</p>
              ) : (
                items.map((n) => (
                  <div key={n.id} className="flex items-start gap-3 border-b px-4 py-3 last:border-0">
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium">{n.title}</p>
                      <p className="line-clamp-2 text-xs text-slate-500">{n.message}</p>
                      <p className="mt-1 text-[11px] text-slate-400">
                        {new Date(n.created_at).toLocaleString('en-IN')}
                      </p>
                    </div>
                    <button
                      onClick={() => readOne(n.id)}
                      className="shrink-0 text-xs font-semibold text-brand-600 hover:underline"
                    >
                      Mark read
                    </button>
                  </div>
                ))
              )}
            </div>
            <Link
              to="/notifications"
              onClick={() => setOpen(false)}
              className="block border-t px-4 py-2.5 text-center text-sm font-medium text-brand-600 hover:bg-slate-50"
            >
              View all
            </Link>
          </div>
        </>
      )}
    </div>
  )
}
