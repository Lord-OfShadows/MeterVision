/// Endpoint paths, checked against `backend/app/main.py` and its routers.
class ApiConstants {
  /// Android emulator loopback to the host machine's FastAPI process.
  /// iOS simulator / desktop: use http://127.0.0.1:8000
  /// Physical device: use your machine's LAN IP, e.g. http://192.168.1.20:8000
  ///
  /// Override at build time without touching source:
  ///   flutter run --dart-define=API_BASE_URL=http://192.168.1.20:8000
  ///
  /// NOTE: plain HTTP is only permitted for the hosts whitelisted in
  /// android/app/src/main/res/xml/network_security_config.xml
  static const String baseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'http://127.0.0.1:8000',
  );

  // ---------------------------------------------------------------
  // Auth  (app/routers/auth.py - mounted)
  // ---------------------------------------------------------------

  /// Wrapped in APIResponse -> unwrap to LoginData.
  static const String login = '/auth/login';

  /// Wrapped in APIResponse -> unwrap to UserProfile.
  static const String me = '/auth/me';

  /// Wrapped in APIResponse -> unwrap to RefreshSessionData.
  /// Rotates BOTH tokens, so both must be written back.
  static const String authRefresh = '/auth/refresh';

  /// Server-side no-op (JWTs are stateless and there is no blacklist table).
  /// Clearing local storage is what actually ends the session.
  static const String authLogout = '/auth/logout';

  static const String authRegister = '/auth/register';

  // ---------------------------------------------------------------
  // Consumers  (app/routers/consumer.py)
  //
  // Returns a BARE list[ConsumerResponse], not the APIResponse envelope.
  // For a field officer the server returns ONLY the consumers actively
  // assigned to them (officer_assignments); paging via page/page_size and
  // the X-Total-Count header.
  // ---------------------------------------------------------------

  static const String consumers = '/consumers/';
  static const String consumersSearch = '/consumers/search';

  // ---------------------------------------------------------------
  // Readings  (app/routers/readings.py - mounted)
  //
  // Bare ReadingResponse / list[ReadingResponse].
  // ---------------------------------------------------------------

  /// 201 + bare ReadingResponse. officer_id is taken from the JWT. Accepts an
  /// optional client_reading_id; the app submits through [syncRoot] instead.
  static const String readingsCreate = '/readings/create';
  static const String readingsList = '/readings/';

  // ---------------------------------------------------------------
  // Images  (app/routers/images.py)
  //
  // multipart/form-data: reading_id and file are required; latitude and
  // longitude are optional (omitted when there is no GPS fix).
  // ---------------------------------------------------------------

  static const String imagesUpload = '/images/upload';

  // ---------------------------------------------------------------
  // Sync  (app/routers/sync.py)
  //
  // POST /sync/ creates a reading idempotently on client_reading_id and
  // returns {result: created|duplicate, reading_id, ...}; reusing an id for
  // different data is a 409. `device_id` is a query parameter.
  // retry-failed / mark-synced / mark-failed are admin-only and not used
  // by the field app.
  // ---------------------------------------------------------------

  static const String syncRoot = '/sync/';
  static const String syncBulk = '/sync/bulk';
  static const String syncPending = '/sync/pending';

  // ---------------------------------------------------------------
  // OCR  (app/routers/ocr.py)
  //
  // Keyed on image_id / reading_id, so server OCR can only run AFTER the
  // reading and its photo exist.
  // ---------------------------------------------------------------

  /// POST /ocr/process/{image_id} -> OCRResultResponse incl. validation_status
  /// (match | mismatch | inconclusive | unsupported). Safe to call again:
  /// the result is stored once per reading.
  static const String ocrProcess = '/ocr/process';

  /// GET /ocr/{reading_id}. (PUT /ocr/{ocr_id}/verify is reviewer-only.)
  static const String ocrRoot = '/ocr';

  static const String health = '/health';

  // ---------------------------------------------------------------
  // NOT AVAILABLE
  // ---------------------------------------------------------------
  //
  //  bills / tariffs
  //                No table, no model, no route anywhere in the backend.
  //                Provisional bill calculation cannot be implemented yet.

  /// Client-side ceiling on sync attempts.
  /// Mirrors `settings.MAX_SYNC_RETRIES` in app/core/config.py.
  static const int maxSyncRetries = 5;

  /// Client-side pre-check that mirrors the server default
  /// (`settings.MAX_IMAGE_SIZE_MB`, 10 MB, answered with 413). Keep in sync
  /// if the server limit is changed.
  static const int maxImageSizeMb = 10;

  /// Server default for settings.OCR_LOW_CONFIDENCE (display only; the
  /// server decides the OCR status and validation verdict).
  static const double ocrLowConfidence = 0.70;
}

// =====================================================================
// Enums
//
// Dart names stay camelCase for the UI; `wireValue` is the exact string
// the FastAPI/Supabase layer expects. Never send `.name` over the wire.
//
// All verified against app/models/enums.py.
// =====================================================================

/// `app.models.enums.MeterType`
enum MeterType { electroMechanical, digital }

extension MeterTypeX on MeterType {
  String get wireValue {
    switch (this) {
      case MeterType.digital:
        return 'digital';
      case MeterType.electroMechanical:
        return 'electromechanical';
    }
  }

  String get label {
    switch (this) {
      case MeterType.digital:
        return 'Digital';
      case MeterType.electroMechanical:
        return 'Electro-Mechanical';
    }
  }

  static MeterType? fromWire(String? value) {
    switch (value) {
      case 'digital':
        return MeterType.digital;
      case 'electromechanical':
        return MeterType.electroMechanical;
      default:
        return null;
    }
  }
}

/// `app.models.enums.ReadingStatus`
enum ReadingStatus { pending, completed, review, rejected }

extension ReadingStatusX on ReadingStatus {
  String get wireValue => name;

  String get label {
    switch (this) {
      case ReadingStatus.pending:
        return 'Pending';
      case ReadingStatus.completed:
        return 'Completed';
      case ReadingStatus.review:
        return 'Needs Review';
      case ReadingStatus.rejected:
        return 'Rejected';
    }
  }

  static ReadingStatus fromWire(String? value) {
    switch (value) {
      case 'completed':
        return ReadingStatus.completed;
      case 'review':
        return ReadingStatus.review;
      case 'rejected':
        return ReadingStatus.rejected;
      case 'pending':
      default:
        return ReadingStatus.pending;
    }
  }
}

/// `app.models.enums.SyncStatus` - note `success`, not `synced`.
enum SyncStatus { pending, success, failed }

extension SyncStatusX on SyncStatus {
  String get wireValue => name;

  String get label {
    switch (this) {
      case SyncStatus.pending:
        return 'Pending';
      case SyncStatus.success:
        return 'Synced';
      case SyncStatus.failed:
        return 'Failed';
    }
  }

  static SyncStatus fromWire(String? value) {
    switch (value) {
      case 'success':
        return SyncStatus.success;
      case 'failed':
        return SyncStatus.failed;
      case 'pending':
      default:
        return SyncStatus.pending;
    }
  }
}

/// `app.models.enums.UserRole`
enum UserRole { admin, officer, lcr }

extension UserRoleX on UserRole {
  String get wireValue => name;

  String get label {
    switch (this) {
      case UserRole.admin:
        return 'Admin Officer';
      case UserRole.lcr:
        return 'LCR Verification';
      case UserRole.officer:
        return 'Field Officer';
    }
  }

  static UserRole fromWire(String? value) {
    switch (value) {
      case 'admin':
        return UserRole.admin;
      case 'lcr':
        return UserRole.lcr;
      case 'officer':
      default:
        return UserRole.officer;
    }
  }
}

/// `app.models.enums.ImageQuality`. `POST /images/upload` returns a
/// preliminary sharpness verdict on the whole photo (ok | blur); after OCR
/// the server replaces it with the verdict for the reading area
/// (ok | blur | reflection | irrelevant).
enum ImageQuality { ok, blur, reflection, irrelevant }

extension ImageQualityX on ImageQuality {
  String get wireValue => name;

  bool get needsRecapture => this != ImageQuality.ok;

  String get label {
    switch (this) {
      case ImageQuality.ok:
        return 'Image looks good';
      case ImageQuality.blur:
        return 'Image is blurred';
      case ImageQuality.reflection:
        return 'Glare or reflection on the meter';
      case ImageQuality.irrelevant:
        return 'This does not look like a meter';
    }
  }

  static ImageQuality? fromWire(String? value) {
    switch (value) {
      case 'ok':
        return ImageQuality.ok;
      case 'blur':
        return ImageQuality.blur;
      case 'reflection':
        return ImageQuality.reflection;
      case 'irrelevant':
        return ImageQuality.irrelevant;
      default:
        return null;
    }
  }
}

class HiveBoxes {
  static const String pendingReadings = 'pending_readings';
  static const String consumersCache = 'consumers_cache';
  static const String authBox = 'auth_box';
}