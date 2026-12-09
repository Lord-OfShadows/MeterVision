import { useCallback, useEffect, useMemo, useState } from 'react'
import { listUsers } from '../api/users'
import { listConsumers } from '../api/consumers'
import { listAssignments, assignConsumers, removeAssignment } from '../api/assignments'
import { extractErrorMessage } from '../api/client'
import type { Assignment, Consumer, User } from '../types/api'
import { Spinner } from '../components/Spinner'
import { useToast } from '../hooks/useToast'

/**
 * Admin only. A field officer only sees, and can only submit readings for,
 * consumers assigned to them here (backend /assignments).
 */
export function Officers() {
  const [users, setUsers] = useState<User[]>([])
  const [consumers, setConsumers] = useState<Consumer[]>([])
  const [assignments, setAssignments] = useState<Assignment[]>([])
  const [officerId, setOfficerId] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const { showToast } = useToast()

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [u, c, a] = await Promise.all([listUsers(), listConsumers(), listAssignments()])
      setUsers(u)
      setConsumers(c)
      setAssignments(a.rows)
      // Pick the first officer only when none is selected yet.
      const first = u.find((x) => x.role === 'officer')
      if (first) setOfficerId((current) => current || first.id)
    } catch (e) {
      showToast(extractErrorMessage(e, 'Unable to load officers'), 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])
  useEffect(() => {
    loadAll()
  }, [loadAll])

  const officers = users.filter((u) => u.role === 'officer')
  const consumerById = useMemo(() => new Map(consumers.map((c) => [c.id, c])), [consumers])
  const countFor = (id: string) => assignments.filter((a) => a.officer_id === id).length
  const mine = assignments.filter((a) => a.officer_id === officerId)
  const assignedIds = new Set(mine.map((a) => a.consumer_id))
  const available = consumers.filter((c) => !assignedIds.has(c.id))

  const assign = async () => {
    if (!officerId || picked.length === 0) return
    setBusy(true)
    try {
      await assignConsumers(officerId, picked)
      showToast(`Assigned ${picked.length} consumer(s)`, 'success')
      setPicked([])
      const a = await listAssignments()
      setAssignments(a.rows)
    } catch (e) {
      showToast(extractErrorMessage(e, 'Unable to assign'), 'error')
    } finally {
      setBusy(false)
    }
  }
  const remove = async (a: Assignment) => {
    try {
      await removeAssignment(a.id)
      showToast('Assignment removed', 'success')
      setAssignments((prev) => prev.filter((x) => x.id !== a.id))
    } catch (e) {
      showToast(extractErrorMessage(e, 'Unable to remove assignment'), 'error')
    }
  }

  if (loading)
    return (
      <div className="flex h-80 items-center justify-center">
        <Spinner className="h-7 w-7" />
      </div>
    )
  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-bold">Officers & Assignments</h2>
        <p className="text-sm text-slate-500">
          Field officers only see, and can only submit readings for, the consumers assigned to them.
        </p>
      </div>

      <div className="overflow-x-auto rounded-xl border bg-white shadow-sm">
        <table className="min-w-[700px] w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
            <tr>
              {['Name', 'Email', 'Role', 'Status', 'Assigned consumers'].map((x) => (
                <th key={x} className="px-4 py-3">
                  {x}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {users.map((u) => (
              <tr key={u.id} className={u.id === officerId ? 'bg-brand-50/50' : ''}>
                <td className="px-4 py-3 font-medium">{u.name}</td>
                <td className="px-4 py-3">{u.email}</td>
                <td className="px-4 py-3 capitalize">{u.role}</td>
                <td className="px-4 py-3">
                  {u.is_active === false ? <span className="text-rose-600">Inactive</span> : 'Active'}
                </td>
                <td className="px-4 py-3">
                  {u.role === 'officer' ? (
                    <button
                      onClick={() => {
                        setOfficerId(u.id)
                        setPicked([])
                      }}
                      className="rounded-md border px-2.5 py-1 text-xs font-semibold hover:bg-slate-50"
                    >
                      {countFor(u.id)} · Manage
                    </button>
                  ) : (
                    '—'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {officers.length === 0 ? (
        <p className="text-sm text-slate-500">No field officers yet.</p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          <section className="rounded-xl border bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between gap-3">
              <h3 className="font-semibold">Assigned to</h3>
              <select
                value={officerId}
                onChange={(e) => {
                  setOfficerId(e.target.value)
                  setPicked([])
                }}
                className="rounded-lg border bg-white px-3 py-1.5 text-sm"
              >
                {officers.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
              </select>
            </div>
            {mine.length === 0 ? (
              <p className="mt-4 text-sm text-slate-400">
                No consumers assigned. This officer will see an empty list in the app.
              </p>
            ) : (
              <ul className="mt-4 divide-y text-sm">
                {mine.map((a) => {
                  const c = consumerById.get(a.consumer_id)
                  return (
                    <li key={a.id} className="flex items-center justify-between py-2.5">
                      <div>
                        <p className="font-medium">{c ? c.consumer_name : a.consumer_id.slice(0, 10) + '…'}</p>
                        <p className="text-xs text-slate-400">
                          {c
                            ? `${c.consumer_number} · meter ${c.meter_number} · ${c.subdivision || '—'}`
                            : 'archived consumer'}
                        </p>
                      </div>
                      <button
                        onClick={() => remove(a)}
                        className="rounded-md border border-rose-200 px-2.5 py-1 text-xs font-semibold text-rose-600 hover:bg-rose-50"
                      >
                        Remove
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </section>
          <section className="rounded-xl border bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between">
              <h3 className="font-semibold">Add consumers</h3>
              <button
                disabled={busy || picked.length === 0}
                onClick={assign}
                className="rounded-lg bg-brand-600 px-4 py-1.5 text-sm font-semibold text-white disabled:opacity-50"
              >
                Assign {picked.length || ''}
              </button>
            </div>
            {available.length === 0 ? (
              <p className="mt-4 text-sm text-slate-400">Every consumer is already assigned to this officer.</p>
            ) : (
              <ul className="mt-4 max-h-80 divide-y overflow-y-auto text-sm thin-scroll">
                {available.map((c) => (
                  <li key={c.id}>
                    <label className="flex cursor-pointer items-center gap-3 py-2.5">
                      <input
                        type="checkbox"
                        checked={picked.includes(c.id)}
                        onChange={(e) =>
                          setPicked((p) => (e.target.checked ? [...p, c.id] : p.filter((x) => x !== c.id)))
                        }
                      />
                      <span>
                        <span className="font-medium">{c.consumer_name}</span>
                        <span className="block text-xs text-slate-400">
                          {c.consumer_number} · meter {c.meter_number} · {c.subdivision || '—'}
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </div>
  )
}
