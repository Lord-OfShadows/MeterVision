import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_exception.dart';
import '../models/ocr_result.dart';
import '../services/ocr_service.dart';
import 'core_providers.dart';
import 'sync_provider.dart';

// There is no pre-submit OCR. The officer types the reading from the meter;
// the server runs OCR on the uploaded photo afterwards and compares the two.
// (The former StubOcrService, which pre-filled a random number, was removed.)

final ocrServiceProvider = Provider<OcrService>((ref) {
  return ApiOcrService(ref.watch(apiClientProvider));
});

/// Identifies one post-submit check. Needs value equality because Riverpod
/// families key their providers on it.
class OcrReviewArgs {
  final String imageId;
  final String officerReading;

  /// Queued draft id; marked complete once the server has processed the photo.
  final String? localId;

  const OcrReviewArgs({
    required this.imageId,
    required this.officerReading,
    this.localId,
  });

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      (other is OcrReviewArgs &&
          other.imageId == imageId &&
          other.officerReading == officerReading &&
          other.localId == localId);

  @override
  int get hashCode => Object.hash(imageId, officerReading, localId);
}

enum OcrReviewStage {
  processing,

  /// The server's OCR agrees with the officer's reading.
  agreed,

  /// The server's OCR read a different value; the reading has been sent to
  /// LCR review. The officer's value is NOT changed by the app.
  flaggedForReview,

  /// OCR could not confidently read the photo (or the photo quality was
  /// poor). The officer's reading stands and follows normal review.
  inconclusive,

  failed,
}

class OcrReviewState {
  final OcrReviewStage stage;
  final OcrResult? result;
  final String officerReading;
  final String? errorMessage;

  const OcrReviewState({
    required this.stage,
    required this.officerReading,
    this.result,
    this.errorMessage,
  });

  bool get isProcessing => stage == OcrReviewStage.processing;

  OcrReviewState copyWith({
    OcrReviewStage? stage,
    OcrResult? result,
    String? errorMessage,
  }) {
    return OcrReviewState(
      stage: stage ?? this.stage,
      result: result ?? this.result,
      officerReading: officerReading,
      errorMessage: errorMessage,
    );
  }
}

/// Starts server-side OCR for the uploaded photo and reports the server's
/// validation verdict. It never overwrites the officer's reading: deciding
/// between the officer and the model is a reviewer's job (the server routes
/// mismatches to LCR, where a reviewer can apply a corrected value).
class OcrReviewNotifier extends StateNotifier<OcrReviewState> {
  final OcrService _service;
  final OcrReviewArgs _args;
  final Future<void> Function(String localId) _onProcessed;

  OcrReviewNotifier(this._service, this._args, this._onProcessed)
      : super(
          OcrReviewState(
            stage: OcrReviewStage.processing,
            officerReading: _args.officerReading,
          ),
        ) {
    _run();
  }

  Future<void> _run() async {
    try {
      final result = await _service.processImage(_args.imageId);

      // The draft's work is complete even if this dialog was closed.
      final localId = _args.localId;
      if (localId != null) await _onProcessed(localId);

      if (!mounted) return;
      state = state.copyWith(stage: stageFor(result), result: result);
    } on ApiException catch (e) {
      // The draft stays queued; the sync pass retries OCR later.
      if (!mounted) return;
      state = state.copyWith(
        stage: OcrReviewStage.failed,
        errorMessage: e.displayMessage,
      );
    }
  }

  /// Maps the server's verdict to what the officer is told.
  static OcrReviewStage stageFor(OcrResult result) {
    if (result.validatedMatch) return OcrReviewStage.agreed;
    if (result.validatedMismatch) return OcrReviewStage.flaggedForReview;
    return OcrReviewStage.inconclusive;
  }
}

/// autoDispose so nothing lingers after the confirmation is dismissed.
final ocrReviewProvider = StateNotifierProvider.autoDispose
    .family<OcrReviewNotifier, OcrReviewState, OcrReviewArgs>((ref, args) {
  final sync = ref.read(syncRepositoryProvider);
  return OcrReviewNotifier(
    ref.watch(ocrServiceProvider),
    args,
    sync.markOcrProcessed,
  );
});
