import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/router.dart';
import '../core/theme.dart';
import '../models/capture_result.dart';
import '../widgets/captured_image.dart';

class OcrVerificationScreen extends ConsumerStatefulWidget {
  final CaptureResult capture;

  const OcrVerificationScreen({super.key, required this.capture});

  @override
  ConsumerState<OcrVerificationScreen> createState() =>
      _OcrVerificationScreenState();
}

class _OcrVerificationScreenState extends ConsumerState<OcrVerificationScreen> {
  final _readingController = TextEditingController();

  @override
  void initState() {
    super.initState();

    // Rebuild on every keystroke: the CONFIRM button is gated on the field
    // holding a valid reading, which is evaluated during build.
    _readingController.addListener(_onReadingChanged);
  }

  void _onReadingChanged() => setState(() {});

  @override
  void dispose() {
    _readingController.removeListener(_onReadingChanged);
    _readingController.dispose();
    super.dispose();
  }

  bool get _canContinue =>
      RegExp(r'^\d{1,8}(\.\d{1,2})?$').hasMatch(_readingController.text.trim());

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Enter Reading')),
      body: Column(
        children: [
          SizedBox(
            height: 220,
            width: double.infinity,
            child: CapturedImage(
              imagePath: widget.capture.imagePath,
              fit: BoxFit.cover,
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(AppSpacing.md),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const _ServerCheckInfoCard(),
                  const SizedBox(height: AppSpacing.lg),
                  Text(
                    'Meter Reading',
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  const SizedBox(height: AppSpacing.sm),
                  TextField(
                    controller: _readingController,
                    autofocus: true,
                    keyboardType: const TextInputType.numberWithOptions(
                      decimal: true,
                    ),
                    inputFormatters: [
                      // meter_readings.reading_value is NUMERIC(10,2).
                      FilteringTextInputFormatter.allow(
                        RegExp(r'^\d{0,8}\.?\d{0,2}'),
                      ),
                    ],
                    style: const TextStyle(
                      fontSize: 20,
                      fontWeight: FontWeight.w600,
                    ),
                    decoration: const InputDecoration(
                      hintText: 'Type the reading shown on the meter',
                    ),
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  Text(
                    'Read the value from the physical meter. It is compared '
                    'with the photo on the server after you submit.',
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ],
              ),
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.all(AppSpacing.md),
              child: SizedBox(
                width: double.infinity,
                child: ElevatedButton(
                  onPressed: _canContinue
                      ? () => context.push(
                            AppRoutes.submitReading,
                            extra: SubmitReadingArgs(
                              capture: widget.capture,
                              reading: _readingController.text.trim(),
                            ),
                          )
                      : null,
                  child: const Text('CONFIRM & CONTINUE'),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Explains where the automatic check happens. There is deliberately no
/// on-device "detected reading": a placeholder number next to the input
/// invites officers to copy it instead of reading the meter.
class _ServerCheckInfoCard extends StatelessWidget {
  const _ServerCheckInfoCard();

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Row(
          children: [
            const Icon(Icons.fact_check_outlined, color: AppColors.primary),
            const SizedBox(width: AppSpacing.md),
            Expanded(
              child: Text(
                'Automatic photo check runs on the server after you submit. '
                'If you are offline it runs when the reading syncs.',
                style: Theme.of(context).textTheme.bodyMedium,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
