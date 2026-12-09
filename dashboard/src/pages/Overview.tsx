import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getDashboard } from '../api/dashboard'
import { extractErrorMessage } from '../api/client'
import type { DashboardResponse } from '../types/api'
import { Spinner } from '../components/Spinner'
import { useToast } from '../hooks/useToast'

const number = (n: number) => new Intl.NumberFormat('en-IN').format(n)

const EMPTY_FILTERS = { from_date: '', to_date: '', subdivision: '', officer_id: '' }
type Filters = typeof EMPTY_FILTERS

export function Overview() {
  const [data, setData] = useState<DashboardResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [filters, setFilters] = useState(EMPTY_FILTERS)
  const { showToast } = useToast()

  const load = useCallback(
    async (f: Filters) => {
      setLoading(true)
      setError('')
      try {
        const cleanFilters = Object.fromEntries(Object.entries(f).filter(([, value]) => value.trim()))
        setData(await getDashboard(cleanFilters))
      } catch (e) {
        const message = extractErrorMessage(e, 'Unable to load dashboard')
        setError(message)
        showToast(message, 'error')
      } finally {
        setLoading(false)
      }
    },
    [showToast],
  )

  useEffect(() => {
    void load(EMPTY_FILTERS)
  }, [load])

  if (loading && !data)
    return (
      <div className="flex h-80 items-center justify-center">
        <Spinner className="h-7 w-7" />
      </div>
    )

  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-brand-700">PSPCL MeterVision</p>
        <h2 className="mt-1 text-2xl font-bold tracking-tight">Operations Dashboard</h2>
        <p className="mt-1 text-sm text-slate-500">
          Monitor readings, verification, anomalies and field synchronization.
        </p>
      </div>
      <div className="rounded-xl border bg-white p-4 shadow-sm">
        <div className="grid gap-3 md:grid-cols-5">
          <input
            type="date"
            value={filters.from_date}
            onChange={(e) => setFilters({ ...filters, from_date: e.target.value })}
            className="rounded-lg border px-3 py-2 text-sm"
            aria-label="From date"
          />
          <input
            type="date"
            value={filters.to_date}
            onChange={(e) => setFilters({ ...filters, to_date: e.target.value })}
            className="rounded-lg border px-3 py-2 text-sm"
            aria-label="To date"
          />
          <input
            placeholder="Subdivision"
            value={filters.subdivision}
            onChange={(e) => setFilters({ ...filters, subdivision: e.target.value })}
            className="rounded-lg border px-3 py-2 text-sm"
          />
          <input
            placeholder="Officer ID"
            value={filters.officer_id}
            onChange={(e) => setFilters({ ...filters, officer_id: e.target.value })}
            className="rounded-lg border px-3 py-2 text-sm"
          />
          <button
            onClick={() => void load(filters)}
            disabled={loading}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
          >
            {loading ? 'Loading…' : 'Apply filters'}
          </button>
        </div>
      </div>
      {error && !data && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-5 text-sm text-rose-700">
          <p className="font-semibold">Dashboard data could not be loaded.</p>
          <p className="mt-1">{error}</p>
          <button
            onClick={() => void load(filters)}
            className="mt-3 rounded-lg border border-rose-300 px-3 py-1.5 font-semibold"
          >
            Retry
          </button>
        </div>
      )}
      {data && (
        <>
          {error && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
              Showing last successfully loaded data. Refresh failed: {error}
            </div>
          )}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {[
              ['Consumers', data.summary.total_consumers, '/consumers', 'bg-brand-50 text-brand-700'],
              ['Total readings', data.summary.total_readings, '/readings', 'bg-slate-100 text-slate-700'],
              [
                'Completed today',
                data.summary.completed_today,
                '/readings?status=completed',
                'bg-emerald-50 text-emerald-700',
              ],
              [
                'Pending readings',
                data.summary.pending_readings,
                '/readings?status=pending',
                'bg-amber-50 text-amber-700',
              ],
              [
                'In review',
                data.summary.review_readings ?? 0,
                '/readings?status=review',
                'bg-violet-50 text-violet-700',
              ],
              ['Anomalies', data.summary.anomalies, '/anomalies', 'bg-rose-50 text-rose-700'],
              ['Pending LCR', data.summary.pending_lcr, '/lcr', 'bg-orange-50 text-orange-700'],
              ['Offline pending', data.summary.offline_pending, '/sync', 'bg-violet-50 text-violet-700'],
              ['Sync failed', data.summary.sync_failed ?? 0, '/sync', 'bg-rose-50 text-rose-700'],
            ].map(([label, val, to, cls]) => (
              <Link
                key={String(label)}
                to={String(to)}
                className="rounded-xl border bg-white p-4 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md"
              >
                <div className={`inline-flex rounded-lg px-2.5 py-1 text-xs font-semibold ${cls}`}>{label}</div>
                <p className="mt-4 text-3xl font-bold">{number(Number(val))}</p>
                <p className="mt-1 text-xs text-slate-400">Live backend count</p>
              </Link>
            ))}
          </div>
          <div className="rounded-xl border bg-white p-5 shadow-sm">
            <div>
              <h3 className="font-semibold">Reading activity</h3>
              <p className="text-xs text-slate-400">Trend data returned by backend</p>
            </div>
            {data.trends.length === 0 ? (
              <p className="mt-5 text-sm text-slate-400">No trend data for this filter.</p>
            ) : (
              <div className="mt-6 grid grid-cols-7 gap-3 items-end h-56">
                {data.trends.map((t) => {
                  const max = Math.max(...data.trends.map((x) => x.readings), 1)
                  return (
                    <div key={t.date} className="flex h-full flex-col justify-end gap-2">
                      <div
                        className="rounded-t bg-brand-500"
                        style={{ height: `${Math.max(4, (t.readings / max) * 170)}px` }}
                        title={`${t.readings} readings, ${t.anomalies} anomalies`}
                      />
                      <p className="text-center text-[10px] text-slate-400">{t.date.slice(5)}</p>
                      <p className="text-center text-xs font-semibold">{t.readings}</p>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
          <div className="grid gap-4 md:grid-cols-3">
            <Link to="/anomalies" className="rounded-xl border bg-white p-5 shadow-sm hover:shadow-md">
              <p className="text-sm font-semibold">Anomaly review</p>
              <p className="mt-2 text-sm text-slate-500">{data.summary.anomalies} anomaly cases.</p>
            </Link>
            <Link to="/lcr" className="rounded-xl border bg-white p-5 shadow-sm hover:shadow-md">
              <p className="text-sm font-semibold">LCR verification</p>
              <p className="mt-2 text-sm text-slate-500">{data.summary.pending_lcr} cases awaiting action.</p>
            </Link>
            <Link to="/sync" className="rounded-xl border bg-white p-5 shadow-sm hover:shadow-md">
              <p className="text-sm font-semibold">Offline synchronization</p>
              <p className="mt-2 text-sm text-slate-500">
                {data.summary.offline_pending} pending · {data.summary.sync_failed ?? 0} failed.
              </p>
            </Link>
          </div>
        </>
      )}
    </div>
  )
}
