# Legacy OCR pipeline (EasyOCR + digit model)

> **Status:** fallback. Since Dec 2026 the post-submit photo check (`POST /ocr/process/{image_id}`) uses the meter-reading model by default (`OCR_ENGINE=meter_reader`, see [ML_METER_READER.md](ML_METER_READER.md)). This pipeline runs when `OCR_ENGINE=legacy`, or automatically when the meter-reading models can't load. The validation, anomaly and status rules below (`OCRService`) apply to both engines.

```mermaid
flowchart TD
    P["Photo"] --> R["EXIF rotate"]
    R --> W["Whole-photo EasyOCR<br/>(optionally downscaled)"]
    W --> G["guess_reading: coarse"]
    G --> RS["Rescan crop: digits only, CLAHE"]
    G --> DM["Digit model on the crop<br/>(optional)"]
    RS --> FU{"Fusion"}
    DM --> FU
    FU --> Q["Sharpness · glare · meter type<br/>→ 9-class label"]
    Q --> O["OCRService<br/>status · validation · anomalies"]
```

## Flow (`app/services/ai_service.py`)

1. Decode the photo and apply the **EXIF orientation** tag
   (`meter_core.load_image`). All later coordinates refer to the rotated image.
2. Whole-photo EasyOCR pass, optionally on a copy downscaled to
   `OCR_MAX_IMAGE_SIDE` (default `0` = off). Boxes are mapped back to full
   resolution, so every crop below uses the original pixels.
3. `guess_reading` picks the most reading-like digit cluster (*coarse*).
4. *Rescan*: digits-only EasyOCR on an upscaled, CLAHE-enhanced crop.
5. *Digit model* (`models/digit_reader.pt`, optional) on the same crop.
6. **Fusion** (`app/ml/fusion.py`) decides the machine reading.
7. Sharpness, glare and meter type are measured on the full-resolution
   reading crop → 9-class classification (`meter_core.classify_image`).
8. Serial number and watermark parsing.

`app/services/ocr_service.py` then sets the OCR status, compares with the
officer's value, stores everything (raw candidates in `ocr_results.raw_output`)
and routes problems to review.

## The digit model (checkpoint facts, verified)

* Architecture `MultiDigitNet`: MobileNetV3-Small backbone (576 features) +
  **6 heads × 10 classes**. The checkpoint (252 tensors) loads with
  `strict=True` and outputs shape `(1, 6, 10)`.
* It can only represent **exactly 6 digits 0-9**: no blank class, no decimal
  point, no 5- or 7-digit readings. Shorter readings come out zero-padded.
* It is loaded with `torch.load(weights_only=True)`. If the file is missing
  or corrupt the pipeline logs `ml.digit_model_load_failed` and runs on
  EasyOCR alone (`/health` → `digit_model: missing_or_failed`). It never
  reports a model prediction that did not happen.

The checkpoint was **not** retrained or reinterpreted. Supporting variable
length / decimals needs a new model (see *Future model* below).

## Reading normalisation (`app/ml/reading_parser.py`)

Valid reading: 1–8 integer digits, optional `.` + 1–2 decimals
(`NUMERIC(10,2)`). Spaces, `,` and a trailing `kWh` are removed. Look-alike
letters (`O/o/D/Q→0`, `I/l/|→1`) are mapped **only** when the text is at
least 75% digits and only **one** substitution is needed; anything more
ambiguous is rejected (no reading → human review) rather than guessed.

## Fusion rules (`app/ml/fusion.py`)

| Situation | Result |
|---|---|
| model and OCR agree | reading, source `model+ocr` |
| disagree, OCR corroborated (coarse ≈ rescan) | **no reading** → review |
| disagree, OCR not corroborated, model ≥ `DIGIT_MODEL_OVERRIDE_CONFIDENCE` (0.90) | model reading |
| disagree otherwise | **no reading** → review |
| only one usable source | that source |
| OCR shows a decimal or > 6 digits | model ignored (cannot represent it) |

Previously the model overrode OCR at 0.55 even when both OCR passes agreed.

## OCR status and validation

* `success` = a reading, confidence ≥ `OCR_LOW_CONFIDENCE` (0.70) **and** the
  photo classified `ok`. Everything else that ran is `low_confidence`.
  (`failed` only for manual records; pipeline errors return 503/500 and mark
  the sync item failed.)
* Validation vs the officer value (`ocr_results.validation_status`):
  `match` (|diff| ≤ `OCR_MATCH_TOLERANCE`, default 1 kWh), `mismatch`,
  `inconclusive` (OCR not usable — never counts against the officer),
  `unsupported` (format the pipeline cannot read).
* `mismatch` → anomaly `reading_mismatch` (high) + review + LCR case.
  Poor photo (`blur`/`reflection`/`irrelevant`) → anomaly `image_quality` (low).
  Serial number confidently different from the consumer's meter number →
  `meter_number_mismatch` (medium); a missing or weak serial read is
  `not_found`/`inconclusive`, never a mismatch.
* OCR never approves a reading; approval is always a human decision.

## Meter type

Measured as the share of green/blue LCD-coloured pixels **inside the padded
reading crop** (not the whole photo, where walls and sky also count):
≥ 12% → `digital`, ≤ 3% → `electromechanical`, in between or no reading
region → `unknown` (no taxonomy label is assigned). Spelling is
`electromechanical` everywhere (DB, enums, pipeline).

## Thresholds — none calibrated on labelled data

| Setting | Default | Meaning |
|---|---|---|
| `BLUR_THRESHOLD` | 60 | Laplacian variance of the reading crop |
| glare | 0.18 | share of pixels > 245 in the crop |
| LCD crop thresholds | 0.12 / 0.03 | meter type |
| `OCR_LOW_CONFIDENCE` | 0.70 | success threshold |
| `DIGIT_MODEL_MIN_CONFIDENCE` | 0.55 | model considered at all |
| `DIGIT_MODEL_OVERRIDE_CONFIDENCE` | 0.90 | model may override uncorroborated OCR |
| `OCR_MATCH_TOLERANCE` | 1.0 kWh | match vs officer |
| `ANOMALY_MULTIPLIER` | 3.0 | high consumption vs recent average |
| `ANOMALY_MIN_HISTORY` | 3 | approved readings needed before that rule applies |

`meter_images.blur_score` is the **full photo** sharpness at upload (a
preliminary retake hint); `crop_blur_score` is the **reading crop** from OCR,
which drives the stored quality verdict. They are on different scales.

## Evaluation

`scripts/evaluate_pipeline.py` computes exact-match and digit accuracy,
per-source accuracy, model/OCR disagreement, confidence calibration,
share routed to review, latency (p50/p95) and classification confusion —
**only from labelled rows** of the requested split, and aborts if the same
image appears in another split.

```bash
python -m scripts.evaluate_pipeline --labels labels.csv --images-root photos/ --split test
python -m scripts.evaluate_pipeline ... --max-side 1600    # compare downscaling
```

**What has actually been measured:** nothing on real PSPCL photos — the
repository contains no labelled images (the 1,300-image audit set is not
in the repo). The script was only smoke-tested on synthetic renders:

| Synthetic test | Result |
|---|---|
| 3 rendered 1600×1200 LCD photos (one blurred) | 3/3 exact; blurred one classified `blur` and routed to review; digit model ≈ 0 accuracy (out-of-distribution font) and correctly ignored by fusion |
| same photo upscaled to 4000×3000, `OCR_MAX_IMAGE_SIDE=0` | **no reading**, 41 s on CPU |
| same, `OCR_MAX_IMAGE_SIDE=1600` | correct reading, 25 s on CPU |

The 12 MP result suggests enabling `OCR_MAX_IMAGE_SIDE=1600`, but it is one
synthetic image. Run the script on a labelled held-out set of real photos
(split by meter/visit to avoid near-duplicate leakage) before changing the
default or any threshold.

## Future model (not implemented)

To read variable-length and decimal readings: a CRNN + CTC recogniser (or
an 11-class-per-position head with a blank class) trained on labelled
crops, new label format (full string incl. `.`), a versioned checkpoint
(`MODEL_VERSION`), and evaluation with the script above before replacing
`digit_reader.pt`. Until then fusion ignores the model for such readings.
