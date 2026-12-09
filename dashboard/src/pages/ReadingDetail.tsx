import { useEffect, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { getReadingDetails } from '../api/readings'
import { extractErrorMessage } from '../api/client'
import type { Anomaly, ReadingDetails } from '../types/api'
import { Spinner } from '../components/Spinner'

const when = (v?: string | null) => (v ? new Date(v).toLocaleString('en-IN') : '—')
const validationClass = (s?: string | null) =>
  s === 'match'
    ? 'bg-emerald-50 text-emerald-700'
    : s === 'mismatch'
      ? 'bg-rose-50 text-rose-700'
      : 'bg-slate-100 text-slate-600'
const Field = ({ k, v }: { k: string; v: ReactNode }) => (
  <div>
    <dt className="text-xs text-slate-400">{k}</dt>
    <dd className="mt-1 font-medium break-words">{v ?? '—'}</dd>
  </div>
)
const Card = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="rounded-xl border bg-white p-5 shadow-sm">
    <h3 className="font-semibold">{title}</h3>
    {children}
  </section>
)

export function ReadingDetail() {
  const { id } = useParams()
  const [d, setD] = useState<ReadingDetails | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    if (id)
      getReadingDetails(id)
        .then(setD)
        .catch((e) => setErr(extractErrorMessage(e, 'Unable to load reading details.')))
  }, [id])
  if (err) return <div className="rounded-xl border bg-white p-8 text-rose-600">{err}</div>
  if (!d)
    return (
      <div className="flex h-80 items-center justify-center">
        <Spinner className="h-7 w-7" />
      </div>
    )
  const r = d.reading,
    o = d.ocr,
    c = d.consumer
  const anomalies: Anomaly[] = d.anomalies && d.anomalies.length ? d.anomalies : d.anomaly ? [d.anomaly] : []
  return (
    <div className="space-y-5">
      <Link to="/readings" className="text-sm font-semibold text-brand-700">
        ← Back to readings
      </Link>
      <div>
        <h2 className="text-2xl font-bold">Reading Details</h2>
        <p className="text-sm text-slate-500">{r.id}</p>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="Reading">
          <dl className="mt-4 grid grid-cols-2 gap-4 text-sm">
            <Field k="Consumer" v={c?.consumer_name ? `${c.consumer_name} (${c.consumer_number})` : r.consumer_id} />
            <Field k="Meter" v={c?.meter_number ? `${c.meter_number} · ${c.meter_type ?? ''}` : '—'} />
            <Field
              k="Current"
              v={
                <>
                  {r.reading_value}
                  {r.original_reading_value != null && r.original_reading_value !== r.reading_value && (
                    <span className="ml-1 text-xs font-normal text-slate-400">
                      (officer entered {r.original_reading_value})
                    </span>
                  )}
                </>
              }
            />
            <Field k="Previous" v={r.previous_reading ?? '—'} />
            <Field k="Units" v={r.units_consumed ?? '—'} />
            <Field k="Status" v={r.status} />
            <Field k="Captured" v={when(r.captured_at || r.created_at)} />
            <Field k="Received by server" v={when(r.created_at)} />
            {r.reviewed_at && <Field k="Reviewed" v={when(r.reviewed_at)} />}
            {r.review_remarks && <Field k="Review remarks" v={r.review_remarks} />}
            {r.latitude != null && r.longitude != null && (
              <Field
                k="Location"
                v={
                  <a
                    className="text-brand-700 hover:underline"
                    target="_blank"
                    rel="noreferrer"
                    href={`https://maps.google.com/?q=${r.latitude},${r.longitude}`}
                  >
                    {r.latitude}, {r.longitude}
                  </a>
                }
              />
            )}
          </dl>
        </Card>

        <Card title="Meter photo">
          {d.image ? (
            <>
              <img
                src={d.image.image_url}
                alt="Meter"
                className="mt-4 max-h-80 w-full rounded-lg bg-slate-100 object-contain"
              />
              <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                <Field k="Quality" v={d.image.quality} />
                <Field k="Classification" v={d.image.classification || '—'} />
                <Field k="Blur score (photo)" v={d.image.blur_score != null ? d.image.blur_score.toFixed(1) : '—'} />
                <Field
                  k="Blur score (reading area)"
                  v={d.image.crop_blur_score != null ? d.image.crop_blur_score.toFixed(1) : '—'}
                />
                <Field k="Glare" v={d.image.glare_ratio != null ? `${(d.image.glare_ratio * 100).toFixed(1)}%` : '—'} />
                <Field k="Uploaded" v={when(d.image.uploaded_at)} />
              </dl>
            </>
          ) : (
            <p className="mt-5 text-sm text-slate-400">No meter image attached.</p>
          )}
        </Card>

        <Card title="AI reading (OCR)">
          {o ? (
            <>
              <div className="mt-4 flex items-center gap-3">
                <span className="text-3xl font-bold tracking-wider">
                  {o.verified_reading ?? o.predicted_reading ?? '—'}
                </span>
                {o.validation_status && (
                  <span
                    className={`rounded-full px-2 py-1 text-xs font-semibold ${validationClass(o.validation_status)}`}
                  >
                    {o.validation_status === 'match'
                      ? 'matches officer'
                      : o.validation_status === 'mismatch'
                        ? 'differs from officer'
                        : o.validation_status}
                  </span>
                )}
              </div>
              {!o.predicted_reading && !o.verified_reading && (
                <p className="mt-1 text-xs text-slate-500">
                  The AI was not confident enough to give a reading, so this needs a human check.
                </p>
              )}
              <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                <Field k="Status" v={o.status} />
                <Field k="Confidence" v={o.confidence != null ? `${(Number(o.confidence) * 100).toFixed(0)}%` : '—'} />
                <Field k="Officer entered" v={o.officer_reading ?? r.reading_value} />
                <Field k="Difference" v={o.reading_difference ?? '—'} />
                <Field k="Source" v={o.reading_source ? o.reading_source.replace(/_/g, ' ') : '—'} />
                <Field k="Meter number check" v={o.meter_number_check ?? '—'} />
                <Field k="PSPCL class" v={o.classification ?? '—'} />
                <Field k="How it was checked" v={checkBasis(o.raw_output)} />
                <Field k="Photo advice" v={photoAdvice(o.raw_output)} />
                <Field k="Model" v={o.model_version ?? '—'} />
                <Field k="Processing time" v={o.processing_time_ms != null ? `${o.processing_time_ms} ms` : '—'} />
                {o.verified_reading && (
                  <Field k="Verified by reviewer" v={`${o.verified_reading} · ${when(o.verified_at)}`} />
                )}
              </dl>
            </>
          ) : (
            <p className="mt-4 text-sm text-slate-400">OCR has not been run for this reading yet.</p>
          )}
        </Card>

        <Card title="Field AI suggestion feedback">
          {d.ai_feedback ? (
            <>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <span className="rounded-full bg-slate-100 px-2 py-1 text-xs font-semibold">
                  {d.ai_feedback.outcome.replace(/_/g, ' ')}
                </span>
                {d.ai_feedback.decision && (
                  <span className="rounded-full bg-blue-50 px-2 py-1 text-xs font-semibold text-blue-700">
                    {d.ai_feedback.decision.replace(/_/g, ' ')}
                  </span>
                )}
                {d.ai_feedback.matches_officer_reading != null && (
                  <span
                    className={`rounded-full px-2 py-1 text-xs font-semibold ${d.ai_feedback.matches_officer_reading ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}`}
                  >
                    {d.ai_feedback.matches_officer_reading
                      ? 'AI suggestion matched officer submission'
                      : 'AI suggestion differed from officer submission'}
                  </span>
                )}
              </div>
              <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                <Field k="Suggested reading" v={d.ai_feedback.suggested_reading ?? 'Not offered'} />
                <Field k="Display type" v={d.ai_feedback.display_type ?? '—'} />
                <Field k="Model version" v={d.ai_feedback.model_version ?? '—'} />
                <Field k="Recorded" v={when(d.ai_feedback.created_at)} />
                <Field k="Detector score (uncalibrated)" v={d.ai_feedback.detector_confidence ?? '—'} />
                <Field k="Reader score (uncalibrated)" v={d.ai_feedback.reader_confidence ?? '—'} />
                <Field k="Crop agreement (uncalibrated)" v={d.ai_feedback.variant_agreement ?? '—'} />
              </dl>
              {(d.ai_feedback.reasons?.length ?? 0) > 0 && (
                <div className="mt-3">
                  <p className="text-xs text-slate-400">Reason codes</p>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {(d.ai_feedback.reasons ?? []).map((code) => (
                      <span key={code} className="rounded bg-slate-100 px-2 py-1 text-xs text-slate-600">
                        {code}
                      </span>
                    ))}
                  </div>
                </div>
              )}
              <p className="mt-3 text-xs text-slate-500">
                This is evaluation metadata only. The officer-submitted and approved reading remains authoritative.
              </p>
            </>
          ) : (
            <p className="mt-3 text-sm text-slate-400">
              No AI suggestion feedback was recorded for this reading. This may be an older submission or the AI was
              unavailable.
            </p>
          )}
        </Card>

        <Card title={`Anomalies${anomalies.length > 1 ? ` (${anomalies.length})` : ''}`}>
          {anomalies.length ? (
            <ul className="mt-4 space-y-3 text-sm">
              {anomalies.map((a) => (
                <li key={a.id} className="rounded-lg border p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">
                      {a.anomaly_type ? a.anomaly_type.replace(/_/g, ' ') : 'anomaly'}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-semibold ${a.severity === 'high' ? 'bg-rose-50 text-rose-700' : a.severity === 'medium' ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-slate-600'}`}
                    >
                      {a.severity ?? '—'} · {a.status}
                    </span>
                  </div>
                  <p className="mt-1 text-slate-600">{a.reason ?? '—'}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-4 text-sm text-emerald-600">No anomaly for this reading.</p>
          )}
          {d.lcr_case && (
            <div className="mt-4 rounded-lg bg-violet-50 p-3 text-sm">
              <p className="font-medium text-violet-800">LCR case: {d.lcr_case.status.replace(/_/g, ' ')}</p>
              {d.lcr_case.remarks && <p className="mt-1 text-violet-700">{d.lcr_case.remarks}</p>}
              <Link to="/lcr" className="mt-1 inline-block text-xs font-semibold text-violet-800 hover:underline">
                Open LCR cases →
              </Link>
            </div>
          )}
        </Card>
      </div>
    </div>
  )
}

/** ocr_results.raw_output.class_basis -> plain words for reviewers. */
function checkBasis(raw?: Record<string, unknown> | null): string {
  const basis = raw?.class_basis as string | undefined
  const words: Record<string, string> = {
    validated_match: 'AI read the same number',
    verified_by_photo: "photo confirms the officer's number",
    validated_mismatch: 'AI read a different number',
    exact_agreement: "AI candidate equals the officer's number",
    photo_quality: 'photo problem (blur / glare / no meter)',
    undetermined: 'could not be judged',
    meter_type_unknown: 'meter type unclear',
  }
  return basis ? (words[basis] ?? basis.replace(/_/g, ' ')) : '—'
}

/** Retake advice the photo classifier gave for this photo, if any. */
function photoAdvice(raw?: Record<string, unknown> | null): string {
  const pc = raw?.photo_check as { retake?: boolean; message?: string | null } | null | undefined
  if (!pc) return '—'
  return pc.retake ? (pc.message ?? 'retake advised') : 'photo looks fine'
}
