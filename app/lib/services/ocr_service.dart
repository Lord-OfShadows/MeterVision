import '../core/api_client.dart';
import '../core/constants.dart';
import '../models/ocr_result.dart';

/// Server-side OCR.
///
/// Every endpoint is keyed on `image_id`, `ocr_id` or `reading_id`, and an
/// image cannot exist before its reading does, so OCR runs AFTER the officer
/// submits. There is no on-device OCR: the officer always types the reading
/// from the meter, and the server compares its OCR with that value
/// (`validation_status`) and routes disagreements to LCR review.
///
/// `verifyResult` is a reviewer action (admin / LCR). Field officers get 403
/// from the server; the app does not call it.
abstract class OcrService {
  /// Runs the AI pipeline over an already-uploaded image.
  Future<OcrResult> processImage(String imageId);

  /// Fetches the stored result for a reading, if one exists.
  Future<OcrResult> resultForReading(String readingId);

  /// Records a corrected reading.
  Future<OcrResult> verifyResult({
    required String ocrId,
    required String correctedReading,
    String? remarks,
  });
}

class ApiOcrService implements OcrService {
  final ApiClient _client;

  ApiOcrService(this._client);

  /// POST /ocr/process/{image_id}
  ///
  /// Upserts on `reading_id`, so calling it twice for the same reading updates
  /// the existing row rather than colliding with the UNIQUE constraint. Safe
  /// to retry.
  @override
  Future<OcrResult> processImage(String imageId) async {
    final raw = await _client.post(
      '${ApiConstants.ocrProcess}/$imageId',
      // EasyOCR plus a MobileNet digit pass, on CPU, over a downloaded image.
      // The 30s client default is not enough on modest hardware.
      receiveTimeout: const Duration(minutes: 2),
    );

    return OcrResult.fromJson(ApiClient.asMap(raw));
  }

  /// GET /ocr/{reading_id} - 404s when the pipeline has not run yet.
  @override
  Future<OcrResult> resultForReading(String readingId) async {
    final raw = await _client.get('${ApiConstants.ocrRoot}/$readingId');
    return OcrResult.fromJson(ApiClient.asMap(raw));
  }

  /// PUT /ocr/{ocr_id}/verify
  ///
  /// Sets status to `verified`, stores [remarks] in
  /// `ocr_results.verification_remarks`, and - importantly - also rewrites
  /// `meter_readings.reading_value` and recomputes `units_consumed`. It is the
  /// only endpoint that accepts a corrected reading, since `ReadingCreate`
  /// still has no field for one.
  ///
  /// Backend constraints: corrected_reading is 1..30 chars, remarks <= 500.
  @override
  Future<OcrResult> verifyResult({
    required String ocrId,
    required String correctedReading,
    String? remarks,
  }) async {
    final trimmed = correctedReading.trim();

    final raw = await _client.put(
      '${ApiConstants.ocrRoot}/$ocrId/verify',
      body: {
        'corrected_reading':
            trimmed.length > 30 ? trimmed.substring(0, 30) : trimmed,
        if (remarks != null && remarks.isNotEmpty)
          'remarks': remarks.length > 500 ? remarks.substring(0, 500) : remarks,
      },
    );

    return OcrResult.fromJson(ApiClient.asMap(raw));
  }
}
