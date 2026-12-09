import { useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { listReadings, approveReading, rejectReading } from '../api/readings'
import { extractErrorMessage, DEFAULT_PAGE_SIZE } from '../api/client'
import type { Reading, ReadingStatus } from '../types/api'
import { Spinner } from '../components/Spinner'
import { Pager } from '../components/Pager'
import { useToast } from '../hooks/useToast'
import { useAuth } from '../hooks/useAuth'
import { canReview } from '../auth/roles'

const fmt = (v: string) => new Date(v).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
const statusClass = (s: string) =>
  s === 'completed'
    ? 'bg-emerald-50 text-emerald-700'
    : s === 'rejected'
      ? 'bg-rose-50 text-rose-700'
      : s === 'review'
        ? 'bg-violet-50 text-violet-700'
        : 'bg-amber-50 text-amber-700'

export function Readings() {
  const [search] = useSearchParams()
  const [rows, setRows] = useState<Reading[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [status, setStatus] = useState<ReadingStatus | ''>(() => (search.get('status') as ReadingStatus | null) || '')
  const [selected, setSelected] = useState<Reading | null>(null)
  const [remarks, setRemarks] = useState('')
  const [corrected, setCorrected] = useState('')
  const [busy, setBusy] = useState(false)
  const [modalError, setModalError] = useState('')
  const { showToast } = useToast()
  const { user } = useAuth()

  const load = useCallback(
    async (p: number) => {
      setLoading(true)
      try {
        const res = await listReadings({ ...(status ? { status } : {}), page: p, page_size: DEFAULT_PAGE_SIZE })
        setRows(res.rows)
        setTotal(res.total)
      } catch (e) {
        showToast(extractErrorMessage(e, 'Unable to load readings'), 'error')
      } finally {
        setLoading(false)
      }
    },
    [status, showToast],
  )
  useEffect(() => {
    setPage(1)
    load(1)
  }, [load])

  const open = (r: Reading) => {
    setSelected(r)
    setRemarks('')
    setCorrected('')
    setModalError('')
  }
  const act = async (type: 'approve' | 'reject') => {
    if (!selected) return
    const value = corrected.trim() === '' ? undefined : Number(corrected)
    if (value !== undefined && (!Number.isFinite(value) || value < 0)) {
      setModalError('Corrected reading must be a non-negative number.')
      return
    }
    setBusy(true)
    setModalError('')
    try {
      if (type === 'approve') await approveReading(selected.id, remarks, value)
      else await rejectReading(selected.id, remarks)
      showToast(
        type === 'approve'
          ? value !== undefined
            ? `Approved with corrected reading ${value}`
            : 'Reading approved'
          : 'Reading rejected',
        'success',
      )
      setSelected(null)
      load(page)
    } catch (e) {
      setModalError(extractErrorMessage(e, 'Action failed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold">Meter Readings</h2>
          <p className="text-sm text-slate-500">Review readings submitted by field officers.</p>
        </div>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value as ReadingStatus | '')}
          className="rounded-lg border bg-white px-3 py-2 text-sm"
        >
          <option value="">All statuses</option>
          <option value="pending">Pending</option>
          <option value="review">Review</option>
          <option value="completed">Completed</option>
          <option value="rejected">Rejected</option>
        </select>
      </div>
      <div className="overflow-hidden rounded-xl border bg-white shadow-sm">
        <div className="overflow-x-auto">
          <table className="min-w-[900px] w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                {['Reading', 'Consumer', 'Officer', 'Current', 'Previous', 'Units', 'Status', 'Captured', ''].map(
                  (h) => (
                    <th key={h} className="px-4 py-3">
                      {h}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y">
              {loading ? (
                <tr>
                  <td colSpan={9} className="p-10 text-center">
                    <Spinner className="mx-auto h-6 w-6" />
                  </td>
                </tr>
              ) : rows.length === 0 ? (
                <tr>
                  <td colSpan={9} className="p-10 text-center text-slate-400">
                    No readings found.
                  </td>
                </tr>
              ) : (
                rows.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-mono text-xs">{r.id.slice(0, 8)}…</td>
                    <td className="px-4 py-3 font-medium">{r.consumer_id.slice(0, 10)}…</td>
                    <td className="px-4 py-3">{r.officer_id.slice(0, 10)}…</td>
                    <td className="px-4 py-3 font-semibold">
                      {r.reading_value}
                      {r.original_reading_value != null && r.original_reading_value !== r.reading_value && (
                        <span
                          className="ml-1 text-xs font-normal text-slate-400"
                          title="Officer entered this value; a reviewer corrected it"
                        >
                          (was {r.original_reading_value})
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3">{r.previous_reading ?? '—'}</td>
                    <td className="px-4 py-3">{r.units_consumed ?? '—'}</td>
                    <td className="px-4 py-3">
                      <span className={`rounded-full px-2 py-1 text-xs font-semibold ${statusClass(r.status)}`}>
                        {r.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-500">{fmt(r.captured_at || r.created_at)}</td>
                    <td className="px-4 py-3">
                      <div className="flex gap-2">
                        <Link
                          className="rounded-md border px-2.5 py-1.5 text-xs font-semibold hover:bg-slate-50"
                          to={`/readings/${r.id}`}
                        >
                          View
                        </Link>
                        {canReview(user?.role) && (r.status === 'pending' || r.status === 'review') && (
                          <button
                            onClick={() => open(r)}
                            className="rounded-md bg-brand-600 px-2.5 py-1.5 text-xs font-semibold text-white"
                          >
                            Review
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <Pager
          page={page}
          pageSize={DEFAULT_PAGE_SIZE}
          total={total}
          onPage={(p) => {
            setPage(p)
            load(p)
          }}
        />
      </div>

      {selected && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/40 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
            <h3 className="text-lg font-semibold">Review reading</h3>
            <p className="mt-1 text-sm text-slate-500">
              Officer entered <b>{selected.reading_value}</b>
              {selected.previous_reading != null && <> · previous {selected.previous_reading}</>}
            </p>
            <label className="mt-4 block text-sm font-medium">
              Corrected reading{' '}
              <span className="font-normal text-slate-400">(optional, only if the photo shows a different value)</span>
              <input
                value={corrected}
                onChange={(e) => setCorrected(e.target.value)}
                inputMode="decimal"
                placeholder={String(selected.reading_value)}
                className="mt-1 w-full rounded-lg border px-3 py-2 text-sm"
              />
            </label>
            <textarea
              value={remarks}
              onChange={(e) => setRemarks(e.target.value)}
              placeholder="Remarks (optional)"
              className="mt-3 h-24 w-full rounded-lg border p-3 text-sm"
            />
            {modalError && (
              <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
                {modalError}
              </div>
            )}
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={() => setSelected(null)} className="rounded-lg border px-4 py-2 text-sm">
                Cancel
              </button>
              <button
                disabled={busy}
                onClick={() => act('reject')}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
              >
                Reject
              </button>
              <button
                disabled={busy}
                onClick={() => act('approve')}
                className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
              >
                Approve
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
