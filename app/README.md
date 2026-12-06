# MeterVision officer app

The Flutter app field officers use to read meters. It downloads the officer's assigned consumers, captures a meter photo, asks the backend for an AI reading suggestion, and saves the officer's confirmed reading. Everything is saved on the phone first and synced when there is a connection.

## Highlights

- **Works offline.** Consumers are cached, and every reading is written to a local Hive queue before any network call. A photo is copied into the app's private folder at capture time, so the OS can't clear it before it is synced.
- **Syncs on its own.** When the phone comes back online, the queue drains automatically. The officer can also sync from the sync screen.
- **Safe retries.** Each reading gets a `client_reading_id` at capture time and keeps it on every retry, so the server never stores it twice. A draft remembers how far it got (`readingId`, `imageId`), so a retry carries on from the step that failed.
- **Backoff and dead-letter.** Failures wait 1, 2, 4, 8, 16 minutes (capped at 30). After 5 attempts the draft stops retrying but stays on the phone and is shown on the sync screen.
- **AI is only a suggestion.** The app never submits a predicted reading without the officer's explicit action.
- **Sessions refresh themselves.** On a 401 the API client refreshes the token once (one refresh for many parallel requests) and retries. If that fails, the officer is signed out.

## Screens

```mermaid
flowchart LR
    S["Splash"] -->|"no session"| L["Login"]
    S -->|"session"| D["Dashboard<br/>online state · pending count"]
    L --> D
    D --> C["Consumers<br/>assigned only, cached"]
    D --> SY["Sync<br/>local queue · dead-lettered · server pending"]
    C --> CAP["Capture<br/>camera + GPS"]
    CAP --> V["Verify<br/>AI suggestion · retake advice"]
    V --> SUB["Submit<br/>confirm reading"]
    SUB --> D
```

| Route | Screen | File |
|---|---|---|
| `/` | Splash: restore the session | `screens/splash_screen.dart` |
| `/login` | Login | `screens/login_screen.dart` |
| `/dashboard` | Home: online state, pending count | `screens/dashboard_screen.dart` |
| `/dashboard/consumers` | Assigned consumers, search | `screens/consumer_list_screen.dart` |
| `/dashboard/consumers/capture` | Take the meter photo | `screens/meter_capture_screen.dart` |
| `…/capture/verify` | AI suggestion and retake advice, enter the reading | `screens/ocr_verification_screen.dart` |
| `…/capture/verify/submit` | Review and submit | `screens/submit_reading_screen.dart` |
| `/dashboard/sync` | Sync queue and results | `screens/sync_screen.dart` |

## AI suggestion

On the verify screen the app sends the photo to `POST /api/v1/ml/read-meter` (form field `file`, 15 s timeout):

```mermaid
flowchart TD
    P["Photo"] --> R{"Response"}
    R -->|"auto_suggest"| A["Field pre-filled<br/>officer must confirm or edit"]
    R -->|"needs_confirmation"| B["Suggestion shown, not pre-filled<br/>'Use AI suggestion' or type"]
    R -->|"manual"| C["Empty field, officer types"]
    R -->|"offline · timeout · error"| C
    R -->|"photo_check.retake"| T["Orange Retake card<br/>'Use this photo' always works<br/>no more offers after 3 retakes"]
```

Only the value in the field when the officer continues is submitted. The backend also accepts an optional `ai_feedback` object that records what happened to the suggestion (accepted, edited, rejected, not offered, unavailable); the app doesn't send it yet ([AI_FEEDBACK.md](../backend/docs/AI_FEEDBACK.md)). Details: [ML_READING_FLUTTER_INTEGRATION.md](ML_READING_FLUTTER_INTEGRATION.md) and [backend/docs/MOBILE_READ_METER_API.md](../backend/docs/MOBILE_READ_METER_API.md).

## Submit and sync

```mermaid
sequenceDiagram
    participant UI as Submit screen
    participant Q as Hive queue
    participant API as Backend

    UI->>Q: save draft (client_reading_id, reading, photo path, GPS)
    alt offline
        Q-->>UI: queued offline, syncs when online
    else online
        Q->>API: POST /sync/  → readingId
        Q->>API: POST /images/upload  → imageId
        Q->>API: POST /ocr/process/{imageId}
        API-->>Q: validation result
        Q->>Q: remove draft and local photo
    end
    Note over Q,API: on failure the draft keeps its progress and backs off.<br/>A network error stops the whole pass without using up retries.
```

## Configuration

The backend URL is set at build time:

```bash
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000        # Android emulator → host
flutter run --dart-define=API_BASE_URL=http://192.168.1.20:8000    # phone → laptop on the same Wi-Fi
flutter build apk --release --dart-define=API_BASE_URL=https://api.example.com
```

The default is `http://127.0.0.1:8000`. Android only allows plain HTTP to the hosts listed in `android/app/src/main/res/xml/network_security_config.xml`; add your laptop's LAN IP there to test on a real phone. Everything else must be HTTPS.

Limits mirrored from the backend (in `lib/core/constants.dart`): 5 sync attempts (`MAX_SYNC_RETRIES`) and a 10 MB photo limit (`MAX_IMAGE_SIZE_MB`). Change both sides together.

## Development

Requires Flutter with Dart 3.10.7 or newer.

```bash
cd app
flutter pub get
flutter analyze
flutter test
flutter run
```

## Layout

```
lib/
  main.dart             app entry; keeps the sync provider alive so auto-sync runs
  core/                 API client (dio, token refresh), Hive store, photo store,
                        secure storage, connectivity, location, router, constants
  models/               consumer, reading draft, AI result, OCR result, auth user
  providers/            Riverpod providers: auth, consumers, camera, AI, reading, sync
  services/             repositories for auth, consumers, readings, images, OCR, sync, AI
  screens/              one file per screen
  widgets/              shared widgets
```

## Known limitations

- Uninstalling the app deletes the Hive queue and the stored photos. Officers must sync before reinstalling.
- Drum (mechanical) counters always need manual entry; the model can't read them.
- No push notifications.
- `ai_feedback` is not sent with readings yet, so the dashboard's "Field AI suggestion feedback" card stays empty for app submissions.
