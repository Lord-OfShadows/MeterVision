class MeterReadAiResult {
  final String? reading;
  final String decision;
  final bool requiresConfirmation;
  final List<String> reasons;
  final List<String> warnings;
  final bool displayDetected;
  final String displayType;
  final String meterType;
  final String qualityLabel;
  final String modelVersion;
  final int? processingMs;

  const MeterReadAiResult({
    this.reading,
    required this.decision,
    required this.requiresConfirmation,
    required this.reasons,
    required this.warnings,
    required this.displayDetected,
    required this.displayType,
    required this.meterType,
    required this.qualityLabel,
    required this.modelVersion,
    this.processingMs,
  });

  factory MeterReadAiResult.fromJson(Map<String, dynamic> json) {
    final result = Map<String, dynamic>.from(json['result'] as Map? ?? {});
    final quality = Map<String, dynamic>.from(result['quality'] as Map? ?? {});
    return MeterReadAiResult(
      reading: result['reading']?.toString(),
      decision: result['decision']?.toString() ?? 'manual_reading_required',
      requiresConfirmation: result['requires_confirmation'] != false,
      reasons: (result['reasons'] as List? ?? []).map((e) => e.toString()).toList(),
      warnings: (result['warnings'] as List? ?? []).map((e) => e.toString()).toList(),
      displayDetected: result['display_detected'] == true,
      displayType: result['display_type']?.toString() ?? 'unknown',
      meterType: result['meter_type']?.toString() ?? 'unknown',
      qualityLabel: quality['label']?.toString() ?? 'unknown',
      modelVersion: result['model_version']?.toString() ?? 'unknown',
      processingMs: (result['processing_ms'] as num?)?.toInt(),
    );
  }

  bool get autoSuggest => decision == 'auto_suggest';
  bool get needsConfirmation => decision == 'needs_confirmation';
  bool get manualRequired => decision == 'manual_reading_required' || reading == null;
}
