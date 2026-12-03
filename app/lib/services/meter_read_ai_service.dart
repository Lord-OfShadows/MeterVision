import 'dart:io';

import 'package:dio/dio.dart';
import 'package:http_parser/http_parser.dart';

import '../core/api_client.dart';
import '../models/meter_read_ai_result.dart';

abstract class MeterReadAiService {
  Future<MeterReadAiResult> readMeterPhoto({
    required String imagePath,
    required String accountId,
  });
}

class ApiMeterReadAiService implements MeterReadAiService {
  final ApiClient _client;
  ApiMeterReadAiService(this._client);

  @override
  Future<MeterReadAiResult> readMeterPhoto({
    required String imagePath,
    required String accountId,
  }) async {
    final file = File(imagePath);
    if (!await file.exists()) throw const ApiExceptionForPhoto('Captured photo is missing.');

    final form = FormData.fromMap({
      'image': await MultipartFile.fromFile(
        imagePath,
        filename: imagePath.split(Platform.pathSeparator).last,
        contentType: MediaType('image', 'jpeg'),
      ),
      'account_id': accountId,
      'metadata': '{"source":"flutter_field_app"}',
    });

    final response = await _client.postMultipart(
      '/api/v1/ml/read-meter',
      formData: form,
      receiveTimeout: const Duration(seconds: 15),
    );
    return MeterReadAiResult.fromJson(ApiClient.asMap(response));
  }
}

/// Local validation error; the UI treats it as an AI-unavailable fallback.
class ApiExceptionForPhoto implements Exception {
  final String message;
  const ApiExceptionForPhoto(this.message);
  @override
  String toString() => message;
}
