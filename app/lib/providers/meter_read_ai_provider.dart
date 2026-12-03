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
