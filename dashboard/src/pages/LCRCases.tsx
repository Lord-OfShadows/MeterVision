import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { listLCR, approveLCR, rejectLCR, revisitLCR } from '../api/lcr'
import { extractErrorMessage } from '../api/client'
import type { LCRCase } from '../types/api'
import { Spinner } from '../components/Spinner'
import { useToast } from '../hooks/useToast'

type Decision = 'approve' | 'reject' | 'revisit'
const statusClass = (s: string) =>
  s === 'approved'
    ? 'bg-emerald-50 text-emerald-700'
    : s === 'rejected'
      ? 'bg-rose-50 text-rose-700'
      : s === 'revisit_required'
        ? 'bg-violet-50 text-violet-700'
        : 'bg-amber-50 text-amber-700'
const open = (c: LCRCase) => c.status === 'pending' || c.status === 'revisit_required'

export function LCRCases() {
  const [rows, setRows] = useState<LCRCase[]>([])
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<LCRCase | null>(null)
  const [remarks, setRemarks] = useState('')
  const [corrected, setCorrected] = useState('')
  const [busy, setBusy] = useState(false)
  const [modalError, setModalError] = useState('')
  const { showToast } = useToast()

  const load = useCallback(async () => {
    setLoading(true)
    try {
      setRows(await listLCR())
    } catch (e) {
      showToast(extractErrorMessage(e, 'Unable to load LCR cases'), 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])
  useEffect(() => {
    load()
  }, [load])

  const decide = async (d: Decision) => {
    if (!selected) return
    const value = corrected.trim() === '' ? undefined : Number(corrected)
    if (value !== undefined && (!Number.isFinite(value) || value < 0)) {
      setModalError('Corrected reading must be a non-negative number.')
      return
    }
    if (d === 'revisit' && !remarks.trim()) {
      setModalError('Write in the remarks what the officer should check on the revisit.')
      return
    }
    setBusy(true)
    setModalError('')
    try {
      if (d === 'approve') await approveLCR(selected.id, { remarks, corrected_reading: value })
      else if (d === 'reject') await rejectLCR(selected.id, { remarks })
      else await revisitLCR(selected.id, { remarks })
      showToast(
        d === 'approve' ? 'Case approved' : d === 'reject' ? 'Case rejected' : 'Sent back for a revisit',
        'success',
      )
      setSelected(null)
      load()
    } catch (e) {
      setModalError(extractErrorMessage(e, 'Unable to update LCR case'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-bold">LCR Cases</h2>
        <p className="text-sm text-slate-500">Cases escalated for manual verification.</p>
      </div>
      <div className="overflow-hidden rounded-xl border bg-white shadow-sm overflow-x-auto">
        <table className="min-w-[900px] w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
            <tr>
              {['Case', 'Reading', 'Assigned To', 'Status', 'Corrected', 'Remarks', 'Updated', 'Action'].map((x) => (
                <th key={x} className="px-4 py-3">
                  {x}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {loading ? (
              <tr>
                <td colSpan={8} className="p-10 text-center">
                  <Spinner className="mx-auto h-6 w-6" />
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={8} className="p-10 text-center text-slate-400">
                  No LCR cases.
                </td>
              </tr>
            ) : (
              rows.map((c) => (
                <tr key={c.id}>
                  <td className="px-4 py-3 font-mono text-xs">{c.id.slice(0, 8)}…</td>
                  <td className="px-4 py-3">
                    <Link className="text-brand-700 hover:underline" to={`/readings/${c.reading_id}`}>
                      {c.reading_id.slice(0, 10)}…
                    </Link>
                  </td>
                  <td className="px-4 py-3">{c.assigned_to ? c.assigned_to.slice(0, 10) + '…' : 'Unassigned'}</td>
                  <td className="px-4 py-3">
                    <span className={`rounded-full px-2 py-1 text-xs font-semibold ${statusClass(c.status)}`}>
                      {c.status.replace('_', ' ')}
                    </span>
                  </td>
                  <td className="px-4 py-3">{c.corrected_reading ?? '—'}</td>
                  <td className="px-4 py-3">{c.remarks || '—'}</td>
                  <td className="px-4 py-3 text-xs text-slate-500">{new Date(c.updated_at).toLocaleString('en-IN')}</td>
                  <td className="px-4 py-3">
                    {open(c) && (
                      <button
                        onClick={() => {
                          setSelected(c)
                          setRemarks('')
                          setCorrected('')
                          setModalError('')
                        }}
                        className="rounded bg-brand-600 px-2.5 py-1.5 text-xs font-semibold text-white"
                      >
                        Decide
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {selected && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/40 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
            <h3 className="text-lg font-semibold">LCR decision</h3>
            <p className="mt-1 text-sm text-slate-500">
              Case {selected.id.slice(0, 8)}… ·{' '}
              <Link className="text-brand-700 hover:underline" to={`/readings/${selected.reading_id}`}>
                view reading & photo
              </Link>
            </p>
            <label className="mt-4 block text-sm font-medium">
              Corrected reading <span className="font-normal text-slate-400">(optional, used only when approving)</span>
              <input
                value={corrected}
                onChange={(e) => setCorrected(e.target.value)}
                inputMode="decimal"
                className="mt-1 w-full rounded-lg border px-3 py-2 text-sm"
              />
            </label>
            <textarea
              value={remarks}
              onChange={(e) => setRemarks(e.target.value)}
              placeholder="Remarks (required for Revisit: tell the officer what to check)"
              className="mt-3 h-24 w-full rounded-lg border p-3 text-sm"
            />
            {modalError && (
              <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
                {modalError}
              </div>
            )}
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button onClick={() => setSelected(null)} className="rounded-lg border px-4 py-2 text-sm">
                Cancel
              </button>
              <button
                disabled={busy}
                onClick={() => decide('revisit')}
                className="rounded-lg border border-violet-300 bg-violet-50 px-4 py-2 text-sm font-semibold text-violet-700 disabled:opacity-60"
                title="Officer must visit the meter again"
              >
                Revisit
              </button>
              <button
                disabled={busy}
                onClick={() => decide('reject')}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
              >
                Reject
              </button>
              <button
                disabled={busy}
                onClick={() => decide('approve')}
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
