# Mobile contract: `POST /api/v1/ml/read-meter`

For the Flutter officer app. The endpoint returns a **suggested** reading for a meter photo.
It does not create, submit or approve anything. The officer always confirms or types the
reading, and the app then saves it through the existing readings / images endpoints.

## Request
```
POST /api/v1/ml/read-meter
Authorization: Bearer <access token>          (officer or admin; other roles get 403)
X-Request-ID: <optional, echoed back>
Content-Type: multipart/form-data
```
| field | type | required | notes |
|---|---|---|---|
| `file` | file | yes | JPEG, PNG or WEBP; max `MAX_IMAGE_SIZE_MB` (default 10 MB); max 40 MP. Send the photo as taken; EXIF rotation is applied server-side |
| `meter_id` | string ≤ 64 | no | echoed back for correlation; not used by the model, not stored, not logged |
| `account_id` | string ≤ 64 | no | same |
| `metadata` | JSON object as string ≤ 2000 chars | no | e.g. `{"captured_at": "...", "device": "..."}`; validated, not stored |

The photo is processed in memory and **not stored** by this endpoint. Upload it to
`/images/upload` as usual if it must be kept.

## Response 200
```json
{
  "request_id": "3f2b…",
  "meter_id": "MTR-0001",
  "account_id": "ACC-0001",
  "result": {
    "success": true,
    "reading": "20252",
    "decision": "auto_suggest",
    "requires_confirmation": true,
    "reasons": [],
    "warnings": [],
    "display_detected": true,
    "bbox": [252.6, 239.7, 569.0, 375.8],
    "display_type": "lit_lcd",
    "meter_type": "lcd",
    "quality": {"label": "clear", "image_sharpness": 117.1, "image_brightness": 101.8, "glare_fraction": 0.0036,
                "display_sharpness": 49.6, "display_contrast": 196.0},
    "confidence": {"detector": 0.7322, "reader": 0.9998, "variant_agreement": 1.0,
                   "complete_on_wider_crop": true, "calibrated": false},
    "detections": 1,
    "image": {"width": 720, "height": 1280},
    "model_version": "metervision-reader-2026.11-det_r2-reader_r2",
    "processing_ms": 138
  }
}
```
(A real response for a test photo: a clear back-lit LCD.)

| field | meaning |
|---|---|
| `decision` | `auto_suggest` · `needs_confirmation` · `manual` (drives the UI) |
| `reading` | digits only, no leading zeros, integer kWh; `null` whenever `decision` is `manual` |
| `requires_confirmation` | **always `true`** |
| `reasons` | why the decision was made (codes below) |
| `warnings` | extra information (e.g. `multiple_displays_detected`, `crop_variants_disagree`) |
| `bbox` | `[x1, y1, x2, y2]` in pixels of the uploaded photo after EXIF rotation. Use it to show the crop next to the number |
| `confidence.*` | separate signals, **not probabilities** (`calibrated: false`). Do not show them as "92 % sure" |
| `quality.label` | `clear` · `blurry` · `severe_blur` · `glare` · `dark` · `unknown` |
| `display_type` / `meter_type` | heuristic: `lit_lcd` / `unlit_lcd` / `drum` / `unknown` → `lcd` / `drum` / `unknown` |

Other real outcomes:
- faint grey LCD → `"reading": "13246", "decision": "needs_confirmation", "reasons": ["display_type_unlit_lcd"]`
- drum counter → `"reading": null, "decision": "manual", "reasons": ["drum_counter_not_supported"]`

### Reason codes
- **Manual** (no reading returned):
  - no display / unsupported meter: `no_display_detected`, `drum_counter_not_supported`, `unreadable_display`
  - image problems: `severe_blur`, `empty_image`, `not_an_image`, `image_too_small`, `image_too_large`, `crop_failed`
  - model failures: `reader_failed`, `inference_failed`
- **Needs confirmation:**
  - display: `display_type_unlit_lcd`, `display_type_drum`, `possible_partial_reading`, `unusual_reading_length`, `multiple_displays_disagree`
  - confidence: `low_detector_confidence`, `low_reader_confidence`, `crop_variants_disagree`
  - photo quality: `blurry_display`, `glare`

### `photo_check` (retake advice, Dec 2026)
`result.photo_check` is `null` when the model set has no classifier, else:
```json
{"retake": true, "reasons": ["glare"], "message": "Glare on the glass. Tilt the phone slightly to avoid the reflection.",
 "meter_type": "digital", "readable": true}
```
Show `message` when `retake` is true, with **Retake** and **Use this photo** buttons. Never block the
officer: after a few retakes (the app uses 3) just show the message and carry on. No probabilities are returned.

## Errors
All errors use the backend envelope: `{"detail": {"success": false, "status_code": …, "message": …, "errors": …, "timestamp": …}}`.

| status | when | app behaviour |
|---|---|---|
| 400 | empty file | ask for a new photo |
| 401 | missing / expired token | refresh token, retry once |
| 403 | role not allowed | show error |
| 413 | file > size limit or > 50 MP | compress / retake |
| 415 | not JPEG/PNG/WEBP (checked on declared type AND real content) | retake / re-encode as JPEG |
| 422 | not a decodable image, bad `metadata` JSON, field too long | retake |
| 503 | model not loaded on the server | go straight to manual entry ("Automatic reading unavailable") |
| 500 | unexpected | manual entry |

A photo that decodes but can't be read is **not** an error. It returns 200 with `manual`.

## Timeouts and network
- Server time is ~0.1 s per photo on CPU (`processing_ms`). Upload dominates: resize to ≤ 1600 px on the long side and JPEG quality ~85 before sending (≈ 200–400 KB).
- Suggested client timeouts: connect 5 s, total 15 s. **No automatic retry** except once on 401 after a token refresh. On a timeout or network error, fall back to manual entry immediately.
- **Offline:** the app is offline-first. Never block saving a reading on this call. When offline, take the photo, let the officer type the reading, and sync as today. Optionally call the endpoint later for review; that is not part of this contract.

## Recommended officer UX
1. **Capture:** take the photo, then show "Reading meter…" with a spinner, cancellable.
2. **Show the evidence:** always show the **crop** (from `bbox`) next to the reading field, so the officer compares digits with the photo, not with the model.
3. **Present by decision:**
   - `auto_suggest`: pre-fill the field. The **Confirm** button stays disabled until the officer taps it; there is no auto-advance. Copy: "Suggested from photo. Check every digit."
   - `needs_confirmation`: show the suggestion in an amber box, **not pre-filled**. The officer taps "Use this reading" or types. Show a short hint from `reasons` (e.g. "Display is faint", "Digits may be cut off").
   - `manual`: empty field with the numeric keypad open. Show a short reason ("Mechanical counter: please type the reading", "No display found: retake or type").
4. **Retake:** offer "Retake photo" for `severe_blur`, `no_display_detected`, `blurry_display` and `glare`.
5. **Edit:** the officer may change any digit. Never overwrite the officer's value with the prediction. When the reading is saved, send what happened as the optional `ai_feedback` object on `POST /sync/` (see below).
6. **No silent submission:** a reading is only saved after an explicit officer action. The existing anomaly / review workflow still applies.
7. **Don't show confidence numbers as percentages.** Show the decision colour and reasons instead.

## Recording the officer's choice (`ai_feedback`)
The reading the officer submits (`reading_value`) is always the official one. Alongside it, `POST /sync/`, `/sync/bulk` and `/readings/create` accept an optional `ai_feedback` object.

Copy the values from the ML response:
- `decision`, `reasons`, `display_type`, `model_version`;
- `confidence.detector` → `detector_confidence`;
- `confidence.reader` → `reader_confidence`;
- `confidence.variant_agreement` → `variant_agreement`;
- `reading` → `suggested_reading`.

Set `outcome` to one of:
- `accepted`: kept the suggestion;
- `edited`: changed it;
- `rejected`: dismissed it;
- `not_offered`: decision `manual`, no suggestion;
- `unavailable`: offline, timeout or error.

Store it in the offline draft so it is replayed with the reading. Older app versions simply omit it, and an invalid object is ignored by the server (the reading is still accepted).
Full rules: `docs/AI_FEEDBACK.md`.

## Versioning
`model_version` changes whenever the model or thresholds change. Store it with every reading created from a suggestion.
