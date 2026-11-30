import '../core/location/location_service.dart';

/// A single meter photo capture, plus whatever GPS fix was available at the
/// moment the shutter fired.
///
/// This is the hand-off object between the camera layer and the reading
/// pipeline - a raw CameraController or XFile never leaks past here.
class CaptureResult {
  /// Stable id for the logical reading, generated once when the photo is
  /// taken and reused on every sync retry as `client_reading_id`, so the
  /// server can recognise a retried submission instead of storing it twice.
  final String clientReadingId;

  final String consumerId;
  final String imagePath;
  final DateTime capturedAt;

  /// GPS at capture time. Null when no fix was available; see
  /// [locationFailure] for why.
  final LocationFix? location;

  /// Populated instead of [location] when the fix could not be taken, so the
  /// UI can tell the officer *why* rather than silently recording 0.0.
  final LocationFailure? locationFailure;

  const CaptureResult({
    required this.clientReadingId,
    required this.consumerId,
    required this.imagePath,
    required this.capturedAt,
    this.location,
    this.locationFailure,
  });

  bool get hasLocation => location != null;

  double? get latitude => location?.latitude;
  double? get longitude => location?.longitude;

  CaptureResult copyWith({
    String? clientReadingId,
    String? consumerId,
    String? imagePath,
    DateTime? capturedAt,
    LocationFix? location,
    LocationFailure? locationFailure,
  }) {
    return CaptureResult(
      clientReadingId: clientReadingId ?? this.clientReadingId,
      consumerId: consumerId ?? this.consumerId,
      imagePath: imagePath ?? this.imagePath,
      capturedAt: capturedAt ?? this.capturedAt,
      location: location ?? this.location,
      locationFailure: locationFailure ?? this.locationFailure,
    );
  }
}
