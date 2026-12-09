# AI meter reading in the officer app

How the Flutter app uses `POST /api/v1/ml/read-meter`. The backend contract is in [backend/docs/MOBILE_READ_METER_API.md](../backend/docs/MOBILE_READ_METER_API.md).

## Pieces

| File | Role |
|---|---|
| `lib/models/meter_read_ai_result.dart` | `MeterReadAiResult`: decision, reading, reasons, `photo_check` |
| `lib/services/meter_read_ai_service.dart` | `ApiMeterReadAiService`: sends the photo as multipart field **`file`**, plus `account_id` (consumer id, correlation only) and `metadata`; 15 s receive timeout |
| `lib/providers/meter_read_ai_provider.dart` | Riverpod provider for the request; `retakeCountProvider` and `maxRetakeAdvice = 3` |
| `lib/core/api_client.dart` | `postMultipart` takes a per-request timeout |
| `lib/screens/ocr_verification_screen.dart` | Requests the suggestion when the screen opens and shows the result |

## Flow

```mermaid
sequenceDiagram
    actor O as Officer
    participant V as Verify screen
    participant S as ApiMeterReadAiService
    participant B as Backend

    V->>S: readMeterPhoto(photo, consumerId)
    S->>B: POST /api/v1/ml/read-meter (file, account_id, metadata)
    alt 200
        B-->>S: result
        S-->>V: MeterReadAiResult
        V-->>O: field by decision + Retake card if photo_check.retake
    else error / timeout / offline
        S-->>V: ApiException
        V-->>O: "Automatic reading unavailable. Enter the reading manually."
    end
    O->>V: confirm, edit or type
    V->>V: continue to Submit with the field value only
```

The endpoint doesn't store the photo. The normal submit and sync flow uploads it.

## Officer safety rules

- AI is a suggestion. The app never submits the predicted value on its own.
- `auto_suggest`: the reading pre-fills the field. The officer must confirm it or edit it before continuing.
- `needs_confirmation`: the field is not pre-filled. The officer taps **Use AI suggestion** or types their own value.
- `manual`: nothing is filled in. The officer types the reading.
- API, network or model error: manual entry stays available. No automatic retry.
- Only the officer-confirmed field value goes to the Submit screen.
- The photo, the offline queue and the sync flow are unchanged by this feature.

## Retake advice (`photo_check`)

- `result.photo_check` (`retake`, `reasons`, `message`) drives the orange **Retake** card on the verify screen.
- It is advice only. **Use this photo** always works.
- After 3 retakes for the same consumer the card still shows the message but stops offering another retake.
- After submit, an inconclusive check names the real reason (blur, glare, no meter, drum, digits not confirmed) instead of a generic "photo quality too poor".

## Not done yet

- The optional `ai_feedback` object (what the officer did with the suggestion) is not sent with the reading. The backend accepts it on `POST /sync/`; see [backend/docs/AI_FEEDBACK.md](../backend/docs/AI_FEEDBACK.md).
- The photo crop (`bbox`) is not shown next to the suggested digits, which the contract recommends.

## Device test checklist

Run `flutter analyze` and `flutter test`, then test on a real Android phone with:

1. a clear LCD
2. a faint LCD
3. a blurry or glare-covered photo
4. a mechanical drum meter
5. internet switched off
6. the backend unavailable
7. the officer editing an AI suggestion
8. retaking the photo
