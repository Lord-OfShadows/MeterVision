import { useCallback, useEffect, useState } from 'react'
import { listAuditLogs } from '../api/audit'
import { extractErrorMessage, DEFAULT_PAGE_SIZE } from '../api/client'
import type { AuditLog } from '../types/api'
import { Spinner } from '../components/Spinner'
import { Pager } from '../components/Pager'
import { useToast } from '../hooks/useToast'

const ACTIONS = ['', 'login', 'logout', 'create', 'update', 'approve', 'reject', 'delete', 'sync']
const ENTITIES = [
  '',
  'meter_reading',
  'lcr_case',
  'user',
  'consumer',
  'officer_assignment',
  'meter_image',
  'ocr_result',
  'anomaly',
  'sync_queue',
]

/** Admin only. Who did what, when: logins, submissions, approvals, rejections, LCR decisions… */
export function AuditLogs() {
  const [rows, setRows] = useState<AuditLog[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [action, setAction] = useState('')
  const [entity, setEntity] = useState('')
  const [loading, setLoading] = useState(true)
  const [open, setOpen] = useState<string | null>(null)
  const { showToast } = useToast()

  const load = useCallback(
    async (p: number) => {
      setLoading(true)
      try {
        const r = await listAuditLogs({
          action: action || undefined,
          entity_type: entity || undefined,
          page: p,
          page_size: DEFAULT_PAGE_SIZE,
        })
        setRows(r.rows)
        setTotal(r.total)
      } catch (e) {
        showToast(extractErrorMessage(e, 'Unable to load audit logs'), 'error')
      } finally {
        setLoading(false)
      }
    },
    [action, entity, showToast],
  )
  useEffect(() => {
    setPage(1)
    load(1)
  }, [load])

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold">Audit Logs</h2>
          <p className="text-sm text-slate-500">
            Every login, submission, approval, rejection and LCR decision, newest first.
          </p>
        </div>
        <div className="flex gap-2">
          <select
            value={action}
            onChange={(e) => setAction(e.target.value)}
            className="rounded-lg border bg-white px-3 py-2 text-sm"
          >
            {ACTIONS.map((a) => (
              <option key={a} value={a}>
                {a ? a : 'All actions'}
              </option>
            ))}
          </select>
          <select
            value={entity}
            onChange={(e) => setEntity(e.target.value)}
            className="rounded-lg border bg-white px-3 py-2 text-sm"
          >
            {ENTITIES.map((a) => (
              <option key={a} value={a}>
                {a ? a.replace(/_/g, ' ') : 'All records'}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="overflow-hidden rounded-xl border bg-white shadow-sm">
        <div className="overflow-x-auto">
          <table className="min-w-[900px] w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
              <tr>
                {['When', 'User', 'Action', 'Record', 'Description', ''].map((x) => (
                  <th key={x} className="px-4 py-3">
                    {x}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y">
              {loading ? (
                <tr>
                  <td colSpan={6} className="p-10 text-center">
                    <Spinner className="mx-auto h-6 w-6" />
                  </td>
                </tr>
              ) : rows.length === 0 ? (
                <tr>
                  <td colSpan={6} className="p-10 text-center text-slate-400">
                    No audit entries.
                  </td>
                </tr>
              ) : (
                rows.flatMap((l) => [
                  <tr key={l.id}>
                    <td className="px-4 py-3 text-xs text-slate-500 whitespace-nowrap">
                      {new Date(l.created_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">
                      {l.user_id ? l.user_id.slice(0, 8) + '…' : 'system'}
                    </td>
                    <td className="px-4 py-3">
                      <span className="rounded-full bg-slate-100 px-2 py-1 text-xs font-semibold">{l.action}</span>
                    </td>
                    <td className="px-4 py-3 text-xs">
                      {l.entity_type || '—'}
                      {l.entity_id && <span className="ml-1 font-mono text-slate-400">{l.entity_id.slice(0, 8)}…</span>}
                    </td>
                    <td className="px-4 py-3">{l.description || '—'}</td>
                    <td className="px-4 py-3">
                      {l.metadata && (
                        <button
                          onClick={() => setOpen(open === l.id ? null : l.id)}
                          className="text-xs font-semibold text-brand-700"
                        >
                          {open === l.id ? 'Hide' : 'Details'}
                        </button>
                      )}
                    </td>
                  </tr>,
                  ...(open === l.id && l.metadata
                    ? [
                        <tr key={l.id + '-m'}>
                          <td colSpan={6} className="bg-slate-50 px-4 py-3">
                            <pre className="overflow-auto text-xs text-slate-700">
                              {JSON.stringify(l.metadata, null, 2)}
                            </pre>
                          </td>
                        </tr>,
                      ]
                    : []),
                ])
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
    </div>
  )
}
