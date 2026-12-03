"""
Run the meter-reading pipeline on a batch of photos and write results (+ optional visual report).

    python scripts/run_meter_reader_batch.py --list photos.csv --out out_dir [--report] [--per-category 8]

photos.csv columns: id, path, reference (optional), category (optional)
  * reference: the officer-typed reading, used only to mark correct / incorrect
  * category : any grouping label (e.g. lit_lcd / faint_lcd / drum)

Outputs: out_dir/results.jsonl, out_dir/summary.json and, with --report, out_dir/report.html
(images are embedded, bottom watermark band masked). No account numbers or names are written.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ml.meter_reader.pipeline import load_pipeline, normalise_reading  # noqa: E402

WATERMARK_FRAC = 0.86   # PSPCL billing photos carry a GPS / time stamp below this line


def comparable(ref: str) -> bool:
    return ref.isdigit() and int(ref) > 0


def b64(img, max_w):
    s = max_w / img.shape[1]
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return base64.b64encode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 78])[1]).decode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--per-category", type=int, default=8)
    ap.add_argument("--report-ids", help="comma-separated ids to show in the report (default: first N per category)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pipe = load_pipeline()
    rows = list(csv.DictReader(open(a.list)))
    results = []
    with open(out / "results.jsonl", "w") as f:
        for r in rows:
            data = Path(r["path"]).read_bytes()
            res = pipe.predict_meter(data)
            ref = normalise_reading("".join(ch for ch in (r.get("reference") or "") if ch.isdigit()))
            rec = {"id": r["id"], "category": r.get("category") or "", "reference": ref or None,
                   "comparable": comparable(ref), "correct": (res["reading"] == ref) if res["reading"] and comparable(ref) else None,
                   "result": res}
            results.append(rec)
            f.write(json.dumps(rec) + "\n")

    # summary: decision counts and accuracy of suggested readings (where comparable)
    def stats(rr):
        d = Counter(x["result"]["decision"] for x in rr)
        s = {"n": len(rr), "decisions": dict(d)}
        for dec in ("auto_suggest", "needs_confirmation"):
            c = [x for x in rr if x["result"]["decision"] == dec and x["comparable"]]
            s[f"{dec}_agrees_with_reference"] = f"{sum(bool(x['correct']) for x in c)}/{len(c)}"
        return s
    by = defaultdict(list)
    for x in results:
        by[x["category"]].append(x)
    summary = {"all": stats(results), "by_category": {k: stats(v) for k, v in sorted(by.items())},
               "reasons": dict(Counter(rsn for x in results for rsn in x["result"]["reasons"]).most_common()),
               "mean_processing_ms": round(float(np.mean([x["result"]["processing_ms"] for x in results])), 1),
               "model_version": pipe.model_version,
               "note": "reference = officer-typed reading (unverified); confidence values are not calibrated"}
    json.dump(summary, open(out / "summary.json", "w"), indent=1)
    print(json.dumps(summary, indent=1))
    if a.report:
        report(results, rows, out, a.per_category, a.report_ids)


def report(results, rows, out, per_cat, ids):
    path = {r["id"]: r["path"] for r in rows}
    chosen = []
    if ids:
        want = ids.split(",")
        chosen = [x for x in results if x["id"] in want]
    else:
        seen = Counter()
        for x in results:
            if seen[x["category"]] < per_cat:
                chosen.append(x)
                seen[x["category"]] += 1
    colour = {"auto_suggest": "#1b7f3b", "needs_confirmation": "#b26a00", "manual": "#a11d1d"}
    cards = []
    current = None
    for x in chosen:
        if x['category'] != current:
            current = x['category']
            cards.append(f"</div><h2>{current.replace('_', ' ')}</h2><div class='grid'>")
        img = cv2.imread(path[x["id"]])
        img[int(img.shape[0] * WATERMARK_FRAC):] = 40   # mask GPS / timestamp band
        res = x["result"]
        crop_html = "<div class='nocrop'>no display detected</div>"
        if res["bbox"]:
            b = [int(v) for v in res["bbox"]]
            crop = img[b[1]:b[3], b[0]:b[2]].copy()
            cv2.rectangle(img, (b[0], b[1]), (b[2], b[3]), (0, 0, 255), 4)
            if crop.size:
                crop_html = f"<img class='crop' src='data:image/jpeg;base64,{b64(crop, 320)}'>"
        ok = {True: "✔ correct", False: "✘ incorrect", None: "–"}[x["correct"]]
        conf = res["confidence"]
        cards.append(f"""
<div class='card'>
 <img class='full' src='data:image/jpeg;base64,{b64(img, 240)}'>
 <div class='info'>
  <div class='cat'>{x['category']} · #{x['id']}</div>
  {crop_html}
  <div class='read'>{res['reading'] or '—'}</div>
  <div class='dec' style='color:{colour[res["decision"]]}'>{res['decision'].replace('_', ' ')}</div>
  <div>reference: <b>{x['reference'] or 'n/a'}</b> {ok}</div>
  <div class='small'>detector {conf['detector']} · reader {conf['reader']} · agreement {conf['variant_agreement']} · {res['display_type']} · quality {res['quality']['label']}</div>
  <div class='small'>{', '.join(res['reasons']) or 'no flags'}</div>
 </div>
</div>""")
    html = f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>MeterVision meter-reader demo</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;color:#222}} .grid{{display:flex;flex-wrap:wrap;gap:14px}}
.card{{display:flex;gap:10px;border:1px solid #ddd;border-radius:8px;padding:10px;width:520px;box-sizing:border-box}}
h2{{margin:28px 0 10px;font-size:18px;border-bottom:2px solid #eee;padding-bottom:4px}} .full{{width:240px;border-radius:4px}}
.info{{flex:1}} .crop{{max-width:100%;border:1px solid #ccc;margin:6px 0}} .read{{font-size:28px;font-weight:700;letter-spacing:2px}}
.dec{{font-weight:700;text-transform:uppercase;font-size:13px}} .small{{font-size:12px;color:#555;margin-top:4px}} .cat{{font-size:12px;color:#777}}
.nocrop{{color:#a11d1d;margin:8px 0}}</style></head><body>
<h1>MeterVision meter-reader demo</h1>
<p>Model {results[0]['result']['model_version'] if results else ''}. Experimental: every reading must be confirmed by the officer.
Confidence values are rule inputs, not calibrated probabilities. Reference = officer-typed reading from billing data (unverified).
GPS/time band masked.</p><div class='grid'>{''.join(cards)}</div></body></html>"""
    (out / "report.html").write_text(html)


if __name__ == "__main__":
    main()
