# Meter-reading model service (`/api/v1/ml/read-meter`)

Status: **experimental**. Every suggested reading must be confirmed by the officer; the
service never creates, submits or approves a reading.

The same pipeline is used in two places:

```mermaid
flowchart LR
    APP["Officer app<br/>before submit"] -->|"POST /api/v1/ml/read-meter"| P["predict_meter()"]
    SUB["Uploaded photo<br/>after submit"] -->|"POST /ocr/process/{image_id}<br/>(OCR_ENGINE=meter_reader)"| ADP["MeterReaderOCR adapter"]
    ADP -->|"predict_meter(image, typed=officer value)"| P
    P --> SUG["suggestion + photo_check<br/>(nothing stored)"]
    ADP --> OCR["ocr_results + validation<br/>+ anomalies"]
```

## Current models (`models/meter_reader/`, Dec 2026: madhav_model)
| file | what |
|---|---|
| `detector_det_mv1.onnx` | reading-region detector; same ONNX output format as det_r2 (1, 5, anchors), NMS in the backend |
| `reader_rdr_mv2.onnx` | same CRNN-CTC reader architecture as reader_r2, exported to ONNX (input `x`, output `logits` (B, 48, 11)) |
| `classifier_mv.onnx` | photo classifier: meter type (digital / electromechanical / no_meter) + readable, MobileNetV3-S + 5 quality features |
| `model_registry.json` | version, hashes, verify + retake (`gate`) settings, thresholds, val numbers, limitations |

Trained by Madhav on 7,122 PSPCL photos (15 billing exports) with the same account-level split.
On our 208 val photos (scored vs the officer-typed reading, backend pipeline): display found 97.6 %
(det_r2: 87.5 %), auto_suggest 46 photos with 43 correct (det_r2 + reader_r2: 37 with 33), verify
accepts the typed reading on 129/208 (107/208) and a fake reading (typed minus 50-400) on 0/191 (0/173).

New in the pipeline:
* **reader by file type**: `.onnx` -> `OnnxDigitReader` (onnxruntime), `.pt` -> torch `DigitReader`.
* **verify** (`predict_meter(image, typed="12345")`): CTC score of the typed number vs the reader's own
  best reading, median over the 7 crop variants; `accepted` when >= `verify.accept_min` (0.1). Used by
  `/ocr/process`: an accepted verify turns an inconclusive check into a match (`class_basis`
  `verified_by_photo`); a failed verify alone never marks a reading wrong.
* **photo_check** (classifier): retake advice with a short message for the officer
  (no_meter, too_dark, glare, blur, display_not_found, unreadable). Advice only, never a block.
  A classifier that fails to load only switches the advice off.
* 9 classes: classifier `no_meter` + no display -> Irrelevant Image; the classifier's meter type is
  used when the display-type rule is unsure.

**Rollback:** set `METER_READER_DIR=models/meter_reader_r2` (det_r2 + reader_r2, no classifier) and restart.

## Previous models (`models/meter_reader_r2/`)
| file | what | from |
|---|---|---|
| `detector_det_r2.onnx` | YOLOv8n reading-region detector, ONNX (dynamic shapes, no NMS in graph) | `Capstone_model` det_r2 `best.pt` (sha256 `0fd32c35…`) |
| `reader_r2.pt` | CRNN-CTC digit reader (0.65 M params), `state_dict` | `Capstone_model` `reader_r2.pt` |
| `model_registry.json` | version, hashes, pre/post-processing, training data, metrics, limitations, display-type rule, **thresholds** | |

The previous OCR stack (`app/ml/*`, `models/digit_reader.pt`) is still there. `/ocr/process` uses it with `OCR_ENGINE=legacy`, or automatically when these models can't load (see [ML_PIPELINE.md](ML_PIPELINE.md)).
All earlier checkpoints remain in `Capstone_model/ml/annotation_out/models/`.

Why ONNX for the detector: the backend then needs `onnxruntime` only, not `ultralytics`
(heavy; AGPL-3.0). Parity with the `.pt` checkpoint, checked on 208 val photos with
`scripts/check_detector_parity.py`: **208/208 top boxes match, min IoU 0.9955, max confidence
difference 1.2e-6**. This requires the rectangular letterbox, which is the one Ultralytics `.pt`
inference uses; a square 512×512 letterbox gave only 146/208.

## Pipeline (`app/ml/meter_reader/pipeline.py`, `predict_meter(image)`)

```mermaid
flowchart TD
    A["1. Validate + decode<br/>EXIF rotate, ≤ 40 MP, ≥ 200 px, long side → 1280"] --> B["2. Image quality<br/>sharpness · brightness · glare"]
    B --> C["3. Detect<br/>score ≥ 0.25, NMS 0.7"]
    C --> D{"4. Valid box?<br/>area 0.2–50 %, aspect 1.2–12"}
    D -->|"no"| M["manual<br/>no_display_detected"]
    D -->|"yes"| E["5. 7 crop variants"]
    E --> F["6. Read all 7<br/>majority string + agreement"]
    F --> G["7. Wider-crop completeness check"]
    G --> H["8. Second display?"]
    H --> I["9. Display type<br/>lit_lcd · unlit_lcd · drum"]
    I --> J{"10. Policy"}
    J --> K["auto_suggest"]
    J --> L["needs_confirmation"]
    J --> M2["manual"]
```

1. **Validate / decode:** Pillow `verify`, EXIF rotation, max 40 MP, min side 200 px.
   Long side is reduced to 1280 px, the training resolution; the bbox is mapped back to the uploaded image.
2. **Image quality:** Laplacian sharpness, brightness, glare fraction.
3. **Detect:** score ≥ 0.25, NMS 0.7.
4. **Validate boxes:** area 0.2 %–50 % of the image, aspect 1.2–12.
5. **Crop:** 7 crop variants of the top box (pads 0–7.5 %, ±5 % shifts).
6. **Read:** the reader reads all 7. The majority string is the candidate; variant agreement = majority share.
   Leading zeros are dropped, so `0020252` → `20252` and an all-zero display → `0`.
7. **Completeness check:** a crop one digit-pitch wider on each side must read the same.
   This catches partial reads such as 1**08399** → 8399.
8. **Multiple displays:** a second confident (≥ 0.5), non-overlapping box is read. If it gives a different reading, the result is flagged.
9. **Display type:** colour / polarity rule (`lit_lcd`, `unlit_lcd`, `drum`) on the box centre.
   Fitted on even val image_ids and checked on odd ones against visual tags.
   Held-out: drum recall 26/26, no drum called lit-LCD, 10/61 LCDs routed to manual (safe direction).
10. **Decision:** see `policy.py`.
11. **Structured result:** detector / reader / agreement / quality / decision are kept separate. `calibrated: false`.

Any exception inside inference becomes `manual` with `reading: null`
(`reader_failed` / `inference_failed`). Missing or broken model files mean the pipeline cannot be built (`ModelUnavailable`).
The service then answers **503** and `/health` shows `meter_reader: failed` (status `degraded`).

## Decision policy (thresholds in `model_registry.json`, override with `METER_READER_THRESHOLDS_JSON`)

```mermaid
flowchart TD
    S{"Display found, not a drum,<br/>not severely blurred,<br/>3–8 digits, no failure?"} -->|"no"| MAN["manual<br/>reading = null"]
    S -->|"yes"| T{"Lit LCD, detector ≥ 0.6, reader ≥ 0.8,<br/>7/7 variants agree, complete,<br/>display sharpness ≥ 15, glare ≤ 4 %,<br/>no conflicting display, 4–6 digits?"}
    T -->|"all yes"| AUTO["auto_suggest"]
    T -->|"any no"| NC["needs_confirmation<br/>+ reasons"]
```

- **manual** (no reading returned) when any of these hold:
  - no display detected
  - drum counter
  - severe blur (display sharpness < 3 or image sharpness < 15)
  - reading not 3–8 digits
  - reader/inference failure
  - invalid image
- **auto_suggest** only when all of these hold:
  - lit (back-lit) LCD
  - detector ≥ 0.6 and reader ≥ 0.8
  - all 7 crop variants agree
  - completeness check passes
  - display sharpness ≥ 15
  - glare ≤ 4 %
  - no conflicting second display
  - 4–6 digits
- **needs_confirmation** otherwise, with the reasons listed.

How thresholds were chosen:
- **Detector ≥ 0.6:** on val, det_r1 top-box score ≥ 0.6 was end-to-end correct 33/34.
- **Reader 0.8, full agreement and completeness:** set before the val run, from the round-3 rules.
- **Blur gates:** from the val sweep. Display sharpness is only weakly predictive (crops at 6–15 were correct ~50 % of the time), so the severe-blur gate is deliberately extreme.
- None of these are calibrated probabilities.

## Measured behaviour (val split, 208 real photos, `scripts/run_meter_reader_batch.py`)
| decision | photos | suggested reading = officer-typed reference |
|---|---|---|
| auto_suggest | 37 (18 %) | 33/37. By eye, 3 are model errors (9→3, 9→4, 4→1 at reader confidence ≥ 0.96) and 1 is a wrong reference (#813 shows 2860) |
| needs_confirmation | 67 (32 %) | 43/67 |
| manual | 104 (50 %) | n/a: 61/62 drums, 17/17 photos without a usable display, the rest blurry or unreadable |

Mean processing time: ~85–95 ms per photo on 2 CPU cores (Python, excluding upload).
These val photos also informed checkpoint selection, the display-type rule and the blur gates, so the numbers are optimistic.

**Confident wrong reads exist.** All 7 variants agree, the reader is ≥ 0.96 and the reading is still wrong.
That is why `requires_confirmation` is always `true` and the app must show the photo crop next to the suggestion.

## Known limitations
See `model_registry.json → known_limitations`. In short:
- drums unsupported;
- blur and faint displays are unreliable;
- narrow leading `1` / trailing tenths-digit slips;
- integer readings only;
- automatic training labels;
- display type is a heuristic.

## Commands
```bash
pytest tests/unit/test_meter_reader_pipeline.py tests/unit/test_meter_reader_api.py
python scripts/run_meter_reader_batch.py --list photos.csv --out out/ --report     # demo / batch evaluation
python scripts/check_detector_parity.py --pt <det_r2 best.pt> --images <dir>     # needs ultralytics
```
