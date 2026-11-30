import 'package:uuid/uuid.dart';

import '../core/api_client.dart';
import '../core/api_exception.dart';
import '../core/constants.dart';
import '../core/device/device_identity.dart';
import '../core/local_store.dart';
import '../core/network/connectivity_service.dart';
import '../models/meter_reading_draft.dart';
import 'image_service.dart';

/// Result of `POST /readings/create` (`app.models.reading.ReadingResponse`).
///
/// Backend fields: id, consumer_id, officer_id, reading_value,
/// previous_reading?, units_consumed?, status, created_at
///
/// `previous_reading` is the consumer's baseline when the reading was
/// submitted and `units_consumed` is provisional until the reading is
/// approved (it is null when the value is below the previous reading).
class SubmittedReading {
  final String id;
  final String consumerId;
  final String officerId;
  final double readingValue;
  final double? previousReading;
  final double? unitsConsumed;
  final ReadingStatus status;
  final DateTime? createdAt;

  const SubmittedReading({
    required this.id,
    required this.consumerId,
    required this.officerId,
    required this.readingValue,
    required this.status,
    this.previousReading,
    this.unitsConsumed,
    this.createdAt,
  });

  bool get hasUnits => unitsConsumed != null;

  factory SubmittedReading.fromJson(Map<String, dynamic> json) {
    return SubmittedReading(
      id: json['id']?.toString() ?? '',
      consumerId: json['consumer_id']?.toString() ?? '',
      officerId: json['officer_id']?.toString() ?? '',
      readingValue: (json['reading_value'] as num?)?.toDouble() ?? 0.0,
      previousReading: (json['previous_reading'] as num?)?.toDouble(),
      unitsConsumed: (json['units_consumed'] as num?)?.toDouble(),
      status: ReadingStatusX.fromWire(
        (json['status'] ?? json['reading_status'])?.toString(),
      ),
      createdAt:
          DateTime.tryParse(json['created_at']?.toString() ?? '')?.toLocal(),
    );
  }
}

/// What actually happened when the officer pressed Submit.
class SubmitOutcome {
  /// Null when the device was offline and the reading was queued instead.
  final SubmittedReading? reading;

  /// Null when the photo has not been uploaded yet.
  final UploadedImage? image;

  /// The queued draft's id (= client_reading_id). The confirmation dialog
  /// uses it to mark the draft complete once server OCR has finished.
  final String? localId;

  /// True when nothing reached the server and the draft is sitting in Hive.
  final bool queuedOffline;

  /// True when the reading was created but the photo still needs to go up.
  final bool imagePending;

  const SubmitOutcome({
    this.reading,
    this.image,
    this.localId,
    this.queuedOffline = false,
    this.imagePending = false,
  });

  bool get isFullySynced =>
      reading != null && image != null && !queuedOffline && !imagePending;

  /// The upload-time sharpness check suggests a retake.
  bool get needsRecapture => image?.needsRecapture ?? false;

  String get headline {
    if (queuedOffline) return 'Saved offline';
    return 'Reading submitted';
  }

  String get detail {
    if (queuedOffline) {
      return 'No connection. The reading and photo are stored on this device '
          'and will sync automatically.';
    }
    if (imagePending) {
      return 'The reading was accepted. The photo will upload on the next sync.';
    }
    return 'The reading and photo were accepted by the server.';
  }
}

abstract class ReadingRepository {
  Future<SubmitOutcome> submitReading(MeterReadingDraft draft);
}

/// Offline-first submission.
///
/// Every draft is written to the Hive queue *first*, then pushed. If the push
/// fails for connectivity reasons the draft stays queued and SyncRepository
/// retries it later - the officer is never blocked and no capture is lost.
///
/// The reading is created through `POST /sync/` with the draft's stable
/// client_reading_id, so a retry after a lost response returns the reading
/// that already exists instead of creating a second one. The same call is
/// used by the background sync pass: there is one replay path.
///
/// The draft is NOT removed when the photo is uploaded: it stays until
/// server-side OCR has run (see [SyncRepository.markOcrProcessed]), so a
/// failed OCR call is retried by the next sync pass.
class ApiReadingRepository implements ReadingRepository {
  final ApiClient _client;
  final LocalStore _store;
  final ImageService _imageService;
  final ConnectivityService _connectivity;
  final DeviceIdentity _deviceIdentity;
  final Uuid _uuid;

  ApiReadingRepository(
    this._client,
    this._store,
    this._imageService,
    this._connectivity,
    this._deviceIdentity, {
    Uuid? uuid,
  }) : _uuid = uuid ?? const Uuid();

  @override
  Future<SubmitOutcome> submitReading(MeterReadingDraft draft) async {
    if (!draft.hasValidReading) {
      throw const ApiException(
        type: ApiErrorType.validation,
        message: 'Enter the reading as digits with at most 2 decimals.',
      );
    }

    // The id should already come from the capture; generate one only for
    // callers that did not set it. It is persisted before any network call,
    // so every later retry reuses it.
    final queued =
        draft.localId == null ? draft.copyWith(localId: _uuid.v4()) : draft;

    // 1. Persist locally before anything else touches the network.
    await _store.upsertPendingReading(queued);

    // 2. Pre-flight connectivity check (instant; avoids waiting out a
    //    connect timeout when there is plainly no network).
    if (!await _connectivity.isOnline()) {
      await _store.upsertPendingReading(
        queued.copyWith(
          syncStatus: SyncStatus.pending,
          lastError: 'Captured while offline. Waiting for a connection.',
        ),
      );
      return SubmitOutcome(queuedOffline: true, localId: queued.localId);
    }

    String readingId;

    try {
      // 3. Create (or find, on a retry) the reading row.
      readingId = await createReading(queued);
    } on ApiException catch (e) {
      if (e.isNetworkFailure) {
        await _store.upsertPendingReading(
          queued.copyWith(
            syncStatus: SyncStatus.pending,
            lastError: e.displayMessage,
          ),
        );
        return SubmitOutcome(queuedOffline: true, localId: queued.localId);
      }

      await _store.upsertPendingReading(markFailed(queued, e));
      rethrow;
    }

    // Record the server id immediately so a crash resumes at the photo step.
    final withReadingId = queued.copyWith(readingId: readingId);
    await _store.upsertPendingReading(withReadingId);

    final SubmittedReading? summary = await _fetchSummary(readingId);

    // 4. Attach the photo. A failure here must not lose the reading, so it is
    //    tolerated and retried by the sync pass.
    try {
      final image = await _imageService.uploadImage(
        readingId: readingId,
        filePath: withReadingId.imagePath,
        latitude: withReadingId.latitude,
        longitude: withReadingId.longitude,
      );

      // 5. Photo stored. OCR is started by the confirmation dialog; the draft
      //    stays queued until that completes.
      await _store.upsertPendingReading(
        withReadingId.copyWith(
          imageId: image.imageId,
          syncStatus: SyncStatus.pending,
          lastError: 'Waiting for server-side meter check.',
        ),
      );

      return SubmitOutcome(
        reading: summary,
        image: image,
        localId: withReadingId.localId,
      );
    } on ApiException catch (e) {
      await _store.upsertPendingReading(
        withReadingId.copyWith(
          syncStatus: SyncStatus.pending,
          lastError: 'Reading saved. Photo upload pending: ${e.displayMessage}',
        ),
      );

      return SubmitOutcome(
        reading: summary,
        imagePending: true,
        localId: withReadingId.localId,
      );
    }
  }

  /// Marks a draft failed after a non-network error. Errors that can never
  /// succeed on retry (validation, conflict, forbidden, not found) are
  /// dead-lettered immediately instead of burning the retry budget.
  static MeterReadingDraft markFailed(MeterReadingDraft draft, ApiException e) {
    const permanent = {
      ApiErrorType.validation,
      ApiErrorType.conflict,
      ApiErrorType.forbidden,
      ApiErrorType.notFound,
    };
    final attempt = permanent.contains(e.type)
        ? ApiConstants.maxSyncRetries
        : draft.retryCount + 1;
    return draft.copyWith(
      syncStatus: SyncStatus.failed,
      retryCount: attempt,
      lastError: e.displayMessage,
      nextAttemptAt: attempt >= ApiConstants.maxSyncRetries
          ? null
          : DateTime.now().add(MeterReadingDraft.backoffFor(attempt)),
    );
  }

  /// POST /sync/?device_id=...  ->  SyncQueueResponse
  ///
  /// result: created | duplicate (same client_reading_id + same data) both
  /// return the reading id. A conflict (id reused for different data) is a
  /// 409 and surfaces as ApiException(conflict).
  Future<String> createReading(MeterReadingDraft draft) async {
    final deviceId = await _deviceIdentity.deviceId();
    final raw = await _client.post(
      ApiConstants.syncRoot,
      query: {'device_id': deviceId},
      body: {'reading': draft.toOfflineReadingJson()},
    );

    final readingId = ApiClient.asMap(raw)['reading_id']?.toString() ?? '';
    if (readingId.isEmpty) {
      throw const ApiException(
        type: ApiErrorType.server,
        message: 'The server accepted the reading but returned no id. '
            'It will be retried.',
      );
    }
    return readingId;
  }

  /// GET /readings/{id} - used only to show units on the confirmation
  /// dialog. Best effort: a failure here must not fail the submission.
  Future<SubmittedReading?> _fetchSummary(String readingId) async {
    try {
      final raw = await _client.get('${ApiConstants.readingsList}$readingId');
      return SubmittedReading.fromJson(ApiClient.asMap(raw));
    } on ApiException {
      return null;
    }
  }

  /// GET /readings/ - the server returns only this officer's own readings.
  Future<List<SubmittedReading>> listReadings({
    ReadingStatus? status,
    String? subdivision,
    int page = 1,
    int pageSize = 50,
  }) async {
    final raw = await _client.get(
      ApiConstants.readingsList,
      query: {
        if (status != null) 'status': status.wireValue,
        'subdivision': ?subdivision,
        'page': page,
        'page_size': pageSize,
      },
    );

    return ApiClient.asList(raw).map(SubmittedReading.fromJson).toList();
  }
}

/// Retained for widget tests only.
class InMemoryReadingRepository implements ReadingRepository {
  final List<MeterReadingDraft> _pending = [];

  List<MeterReadingDraft> get pending => List.unmodifiable(_pending);

  @override
  Future<SubmitOutcome> submitReading(MeterReadingDraft draft) async {
    await Future.delayed(const Duration(milliseconds: 400));
    _pending.add(draft);
    return const SubmitOutcome(queuedOffline: true);
  }
}
