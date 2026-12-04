# MeterVision ML Meter Reading — Flutter integration checkpoint

## What changed
- Added `MeterReadAiResult` response model for `POST /api/v1/ml/read-meter`.
- Added `ApiMeterReadAiService` to send the captured photo as multipart `image` and the consumer ID as `account_id`.
- Added a Riverpod provider for the AI read request.
- Extended `ApiClient.postMultipart` to accept a configurable response timeout (15 seconds for this inference request).
- Updated the existing meter-reading verification screen to request AI inference when the screen opens.

## Officer safety rules implemented
- AI is a suggestion only. The app never submits the predicted value automatically.
- `auto_suggest`: candidate pre-fills the field; the officer must explicitly confirm the suggestion or edit the field before continuing.
- `needs_confirmation`: candidate is not prefilled; officer must explicitly tap **Use AI suggestion** or type their own value.
- `manual_reading_required`: no candidate is applied; officer types manually.
- API/network/model errors: manual entry remains available. No automatic retry is performed.
- Only the officer-confirmed field value is passed to the existing Submit Reading workflow.
- Existing photo, offline reading queue, and sync flow are unchanged.

## Endpoint contract
`POST /api/v1/ml/read-meter`
Multipart fields:
- `image` (JPEG)
- `account_id` (consumer ID, correlation only)
- `metadata` (optional JSON string)

The AI endpoint does not save the photo. The existing submit/sync flow remains responsible for image persistence.

## Validation limitation
This package was updated from the provided source ZIP, but Flutter SDK is not installed in the current execution environment, so `flutter analyze` and `flutter test` could not be run here. Run those locally before merging, and then test on an actual Android device with:
1. clear LCD
2. faint LCD
3. blurry/glare image
4. mechanical drum meter
5. internet disabled
6. backend unavailable
7. officer edits an AI suggestion
8. retakes photo

## Dec 2026: Madhav's models (retake advice)
- `POST /api/v1/ml/read-meter` now sends the photo as form field **`file`** (the backend rejects `image`).
- Decision values are `auto_suggest | needs_confirmation | manual`.
- `result.photo_check` (`retake`, `reasons`, `message`) drives the orange **Retake** card on the
  verification screen. Advice only: **Use this photo** always works, and after 3 retakes for the same
  consumer the card stops offering another retake (`retakeCountProvider`, `maxRetakeAdvice`).
- After submit, an inconclusive check no longer says "photo quality too poor (mismatch)"; the message
  names the real reason (blur / glare / no meter / drum / digits not confirmed).
