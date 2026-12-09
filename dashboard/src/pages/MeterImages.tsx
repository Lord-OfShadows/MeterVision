import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getImage, listImages } from '../api/images'
import { extractErrorMessage } from '../api/client'
import type { Image, ImageQuality } from '../types/api'
import { Spinner } from '../components/Spinner'
import { Pager } from '../components/Pager'

const PAGE = 12
const qualityClass = (q: string) =>
  q === 'ok'
    ? 'bg-emerald-50 text-emerald-700'
    : q === 'blur'
      ? 'bg-amber-50 text-amber-700'
      : q === 'reflection'
        ? 'bg-sky-50 text-sky-700'
        : 'bg-rose-50 text-rose-700'

export function MeterImages() {
  const [rows, setRows] = useState<Image[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [quality, setQuality] = useState<ImageQuality | ''>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [id, setId] = useState('')
  const [image, setImage] = useState<Image | null>(null)

  const load = useCallback(
    async (p: number) => {
      setLoading(true)
      setError('')
      try {
        const r = await listImages({ quality: quality || undefined, page: p, page_size: PAGE })
        setRows(r.rows)
        setTotal(r.total)
      } catch (e) {
        setError(extractErrorMessage(e, 'Unable to load images'))
      } finally {
        setLoading(false)
      }
    },
    [quality],
  )
  useEffect(() => {
    setPage(1)
    load(1)
  }, [load])

  const find = async () => {
    if (!id.trim()) return
    try {
      setImage(await getImage(id.trim()))
      setError('')
    } catch (e) {
      setImage(null)
      setError(extractErrorMessage(e, 'Image not found.'))
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold">Image Verification</h2>
          <p className="text-sm text-slate-500">
            Meter photos uploaded from the field, newest first, with the AI quality check.
          </p>
        </div>
        <div className="flex gap-2">
          <select
            value={quality}
            onChange={(e) => setQuality(e.target.value as ImageQuality | '')}
            className="rounded-lg border bg-white px-3 py-2 text-sm"
          >
            <option value="">All quality</option>
            <option value="ok">OK</option>
            <option value="blur">Blur</option>
            <option value="reflection">Reflection</option>
            <option value="irrelevant">Irrelevant</option>
          </select>
          <input
            value={id}
            onChange={(e) => setId(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && find()}
            placeholder="Find by image ID"
            className="w-56 rounded-lg border px-3 py-2 text-sm"
          />
        </div>
      </div>
      {error && <p className="text-sm text-rose-600">{error}</p>}
      {image && (
        <div className="grid gap-5 rounded-xl border bg-white p-5 shadow-sm lg:grid-cols-2">
          <img
            src={image.image_url}
            alt="Meter"
            className="max-h-[420px] w-full rounded-lg bg-slate-100 object-contain"
          />
          <div className="space-y-3 text-sm">
            <p>
              <span className="text-slate-400">Reading</span>{' '}
              <Link className="text-brand-700 hover:underline" to={`/readings/${image.reading_id}`}>
                {image.reading_id}
              </Link>
            </p>
            <p>
              <span className="text-slate-400">Quality</span> {image.quality}
            </p>
            <p>
              <span className="text-slate-400">Classification</span> {image.classification || '—'}
            </p>
            <button onClick={() => setImage(null)} className="rounded-lg border px-3 py-1.5 text-xs">
              Close
            </button>
          </div>
        </div>
      )}
      <div className="overflow-hidden rounded-xl border bg-white shadow-sm">
        {loading ? (
          <div className="p-10 text-center">
            <Spinner className="mx-auto h-6 w-6" />
          </div>
        ) : rows.length === 0 ? (
          <p className="p-10 text-center text-sm text-slate-400">No images yet.</p>
        ) : (
          <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-3">
            {rows.map((im) => (
              <Link
                key={im.id}
                to={`/readings/${im.reading_id}`}
                className="group overflow-hidden rounded-lg border hover:shadow-md"
              >
                <div className="aspect-[4/3] bg-slate-100">
                  <img src={im.image_url} alt="Meter" loading="lazy" className="h-full w-full object-contain" />
                </div>
                <div className="space-y-1 p-3 text-sm">
                  <div className="flex items-center justify-between">
                    <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${qualityClass(im.quality)}`}>
                      {im.quality}
                    </span>
                    <span className="text-xs text-slate-400">
                      {new Date(im.uploaded_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}
                    </span>
                  </div>
                  <p className="truncate text-xs text-slate-500">{im.classification || 'not classified yet'}</p>
                </div>
              </Link>
            ))}
          </div>
        )}
        <Pager
          page={page}
          pageSize={PAGE}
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
