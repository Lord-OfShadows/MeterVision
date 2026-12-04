import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_exception.dart';
import '../models/meter_read_ai_result.dart';
import '../services/meter_read_ai_service.dart';
import 'core_providers.dart';

final meterReadAiServiceProvider = Provider<MeterReadAiService>((ref) {
  return ApiMeterReadAiService(ref.watch(apiClientProvider));
});

final meterReadAiProvider = FutureProvider.family<MeterReadAiResult, ({String imagePath, String accountId})>((ref, args) async {
  return ref.watch(meterReadAiServiceProvider).readMeterPhoto(
    imagePath: args.imagePath,
    accountId: args.accountId,
  );
});

/// Retakes the officer already made after retake advice, per consumer.
/// After [maxRetakeAdvice] the advice is still shown but no longer suggests retaking.
const maxRetakeAdvice = 3;
final retakeCountProvider = StateProvider.family<int, String>((ref, consumerId) => 0);
