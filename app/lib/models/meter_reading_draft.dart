import '../core/constants.dart';

/// A reading captured in the field, before (or while) it reaches the backend.
///
/// This is the unit of work for the offline queue: it is written to the Hive
/// `pending_readings` box and replayed in three idempotent steps:
///
///   1. `POST /sync/`                 creates the reading (client_reading_id)
///   2. `POST /images/upload`         attaches the photo  (deduplicated by hash)
///   3. `POST /ocr/process/{image_id}` runs server-side OCR + validation
///
/// Each step's result ([readingId], [imageId], [ocrProcessed]) is persisted
/// before the next one starts, so a crash or lost connection resumes at the
/// right step instead of repeating work.
///
/// Fields kept on the device only (never sent):
///   * [meterType]     - the consumer record already carries the meter type
///   * [ocrConfidence] - legacy field from the removed pre-submit stub
/// `officer_id` is never sent either: the backend takes it from the JWT.
class MeterReadingDraft {
  /// Stable id of this logical reading, generated when the photo was taken
  /// (see CaptureResult.clientReadingId). It is the Hive key AND the server's
  /// `client_reading_id`: every retry sends the same value, so the backend
  /// returns the existing reading instead of storing a duplicate.
  final String? localId;

  final String consumerId;
  final String imagePath;
  final String meterReading;

  /// Local only - see the class doc.
  final MeterType meterType;

  /// Local only - see the class doc.
  final double? ocrConfidence;

  final DateTime capturedAt;

  /// GPS at capture time. Null when no fix was available - it is sent as
  /// null, never as 0,0 (a real point in the Gulf of Guinea).
  final double? latitude;
  final double? longitude;
  final bool locationAvailable;

  /// Set once the server has accepted the reading (step 1).
  final String? readingId;

  /// Set once `POST /images/upload` returned a real `image_id` (step 2).
  final String? imageId;

  /// Set once `POST /ocr/process/{image_id}` has completed (step 3).
  final bool ocrProcessed;

  final SyncStatus syncStatus;
  final int retryCount;
  final String? lastError;

  /// Earliest time the sync pass may try this draft again (exponential
  /// backoff). Null means "eligible now".
  final DateTime? nextAttemptAt;

  const MeterReadingDraft({
    required this.consumerId,
    required this.imagePath,
    required this.meterReading,
    required this.meterType,
    required this.capturedAt,
    this.localId,
    this.ocrConfidence,
    this.latitude,
    this.longitude,
    this.locationAvailable = false,
    this.readingId,
    this.imageId,
    this.ocrProcessed = false,
    this.syncStatus = SyncStatus.pending,
    this.retryCount = 0,
    this.lastError,
    this.nextAttemptAt,
  });

  /// Numeric value the backend expects for `reading_value`.
  ///
  /// Returns null for text that is not a valid reading, so a typo can never
  /// be submitted as 0.
  double? get parsedReadingValue {
    final cleaned = meterReading.trim().replaceAll(',', '');
    if (!RegExp(r'^\d{1,8}(\.\d{1,2})?$').hasMatch(cleaned)) return null;
    return double.tryParse(cleaned);
  }

  /// Kept for existing callers; prefer [parsedReadingValue].
  double get readingValue => parsedReadingValue ?? 0.0;

  bool get hasValidReading => parsedReadingValue != null;

  /// GPS is only sent when both coordinates are present and not 0,0.
  bool get _hasCoordinates =>
      locationAvailable &&
      latitude != null &&
      longitude != null &&
      !(latitude == 0 && longitude == 0);

  /// True once the reading row exists server-side, so only the photo is left.
  bool get awaitingImageOnly =>
      readingId != null && readingId!.isNotEmpty && imageId == null;

  /// Reading and photo are on the server; only OCR processing is left.
  bool get awaitingOcrOnly =>
      readingId != null &&
      readingId!.isNotEmpty &&
      imageId != null &&
      imageId!.isNotEmpty &&
      !ocrProcessed;

  /// Fully delivered - reading, photo and OCR processing all done.
  bool get isComplete =>
      readingId != null &&
      readingId!.isNotEmpty &&
      imageId != null &&
      imageId!.isNotEmpty &&
      ocrProcessed;

  /// Exhausted its retry budget. Stays in the queue for manual intervention
  /// rather than being retried forever or silently dropped.
  bool get isDeadLettered =>
      syncStatus == SyncStatus.failed &&
      retryCount >= ApiConstants.maxSyncRetries;

  /// Whether the sync pass is allowed to attempt this draft right now.
  bool isEligible(DateTime now) {
    if (isDeadLettered) return false;
    final next = nextAttemptAt;
    return next == null || !now.isBefore(next);
  }

  /// Exponential backoff: 1, 2, 4, 8, 16 minutes, capped at 30.
  static Duration backoffFor(int retryCount) {
    final minutes = 1 << retryCount.clamp(0, 5);
    return Duration(minutes: minutes > 30 ? 30 : minutes);
  }

  // -----------------------------------------------------------------
  // Wire format - POST /readings/create  (app.models.reading.ReadingCreate)
  // -----------------------------------------------------------------

  Map<String, dynamic> toCreateJson() {
    return {
      'client_reading_id': localId,
      'consumer_id': consumerId,
      'reading_value': readingValue,
      'latitude': _hasCoordinates ? latitude : null,
      'longitude': _hasCoordinates ? longitude : null,
      'captured_at': capturedAt.toUtc().toIso8601String(),
    };
  }

  /// Wire format for `POST /sync/` and `/sync/bulk`
  /// (app.models.sync.OfflineReading). The photo itself goes through
  /// `POST /images/upload` once the reading id is known.
  Map<String, dynamic> toOfflineReadingJson() {
    return {
      'client_reading_id': localId,
      'local_id': localId,
      'consumer_id': consumerId,
      'reading_value': readingValue,
      'latitude': _hasCoordinates ? latitude : null,
      'longitude': _hasCoordinates ? longitude : null,
      'captured_at': capturedAt.toUtc().toIso8601String(),
      'image_path': imagePath,
    };
  }

  // -----------------------------------------------------------------
  // Local persistence (Hive) - every field, including client-only ones
  // -----------------------------------------------------------------

  Map<String, dynamic> toJson() {
    return {
      'local_id': localId,
      'consumer_id': consumerId,
      'image_path': imagePath,
      'meter_reading': meterReading,
      'meter_type': meterType.wireValue,
      'ocr_confidence': ocrConfidence,
      'captured_at': capturedAt.toUtc().toIso8601String(),
      'latitude': latitude,
      'longitude': longitude,
      'location_available': locationAvailable,
      'reading_id': readingId,
      'image_id': imageId,
      'ocr_processed': ocrProcessed,
      'sync_status': syncStatus.wireValue,
      'retry_count': retryCount,
      'last_error': lastError,
      'next_attempt_at': nextAttemptAt?.toUtc().toIso8601String(),
    };
  }

  factory MeterReadingDraft.fromJson(Map<String, dynamic> json) {
    return MeterReadingDraft(
      localId: json['local_id']?.toString(),
      consumerId: json['consumer_id']?.toString() ?? '',
      imagePath: json['image_path']?.toString() ?? '',
      meterReading: json['meter_reading']?.toString() ?? '',
      meterType: MeterTypeX.fromWire(json['meter_type']?.toString()) ??
          MeterType.digital,
      ocrConfidence: (json['ocr_confidence'] as num?)?.toDouble(),
      capturedAt:
          DateTime.tryParse(json['captured_at']?.toString() ?? '')?.toLocal() ??
              DateTime.now(),
      latitude: (json['latitude'] as num?)?.toDouble(),
      longitude: (json['longitude'] as num?)?.toDouble(),
      locationAvailable: json['location_available'] == true,
      readingId: json['reading_id']?.toString(),
      imageId: json['image_id']?.toString(),
      // Drafts written by older builds have no OCR step recorded.
      ocrProcessed: json['ocr_processed'] == true,
      syncStatus: SyncStatusX.fromWire(json['sync_status']?.toString()),
      retryCount: (json['retry_count'] as num?)?.toInt() ?? 0,
      lastError: json['last_error']?.toString(),
      nextAttemptAt:
          DateTime.tryParse(json['next_attempt_at']?.toString() ?? '')
              ?.toLocal(),
    );
  }

  /// Note the sentinel booleans: `copyWith` cannot otherwise distinguish
  /// "leave this alone" from "set this back to null", and both
  /// [nextAttemptAt] and [lastError] genuinely need clearing on success.
  MeterReadingDraft copyWith({
    String? localId,
    String? consumerId,
    String? imagePath,
    String? meterReading,
    MeterType? meterType,
    double? ocrConfidence,
    DateTime? capturedAt,
    double? latitude,
    double? longitude,
    bool? locationAvailable,
    String? readingId,
    String? imageId,
    bool? ocrProcessed,
    SyncStatus? syncStatus,
    int? retryCount,
    String? lastError,
    DateTime? nextAttemptAt,
    bool clearLastError = false,
    bool clearNextAttempt = false,
  }) {
    return MeterReadingDraft(
      localId: localId ?? this.localId,
      consumerId: consumerId ?? this.consumerId,
      imagePath: imagePath ?? this.imagePath,
      meterReading: meterReading ?? this.meterReading,
      meterType: meterType ?? this.meterType,
      ocrConfidence: ocrConfidence ?? this.ocrConfidence,
      capturedAt: capturedAt ?? this.capturedAt,
      latitude: latitude ?? this.latitude,
      longitude: longitude ?? this.longitude,
      locationAvailable: locationAvailable ?? this.locationAvailable,
      readingId: readingId ?? this.readingId,
      imageId: imageId ?? this.imageId,
      ocrProcessed: ocrProcessed ?? this.ocrProcessed,
      syncStatus: syncStatus ?? this.syncStatus,
      retryCount: retryCount ?? this.retryCount,
      lastError: clearLastError ? null : (lastError ?? this.lastError),
      nextAttemptAt:
          clearNextAttempt ? null : (nextAttemptAt ?? this.nextAttemptAt),
    );
  }
}
