import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/api_exception.dart';
import '../core/router.dart';
import '../core/theme.dart';
import '../models/capture_result.dart';
import '../models/meter_read_ai_result.dart';
import '../providers/camera_provider.dart';
import '../providers/meter_read_ai_provider.dart';
import '../widgets/captured_image.dart';

class OcrVerificationScreen extends ConsumerStatefulWidget {
  final CaptureResult capture;
  const OcrVerificationScreen({super.key, required this.capture});

  @override
  ConsumerState<OcrVerificationScreen> createState() => _OcrVerificationScreenState();
}

class _OcrVerificationScreenState extends ConsumerState<OcrVerificationScreen> {
  final _readingController = TextEditingController();
  bool _officerConfirmed = false;
  bool _programmaticTextChange = false;
  bool _suggestionUsed = false;
  MeterReadAiResult? _aiResult;
  String? _aiFailure;
  bool _retakeDismissed = false;

  @override
  void initState() {
    super.initState();
    _readingController.addListener(_onReadingChanged);
  }

  void _onReadingChanged() {
    if (!_programmaticTextChange && _readingController.text.trim().isNotEmpty) {
      _officerConfirmed = true; // typing/editing is an explicit officer action
    }
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _readingController.removeListener(_onReadingChanged);
    _readingController.dispose();
    super.dispose();
  }

  bool get _validReading => RegExp(r'^\d{1,8}(\.\d{1,2})?$').hasMatch(_readingController.text.trim());

  void _useSuggestion() {
    final value = _aiResult?.reading;
    if (value == null || value.isEmpty) return;
    _programmaticTextChange = true;
    _readingController.text = value;
    _programmaticTextChange = false;
    setState(() {
      _suggestionUsed = true;
      _officerConfirmed = true;
    });
  }

  @override
  Widget build(BuildContext context) {
    final aiAsync = ref.watch(meterReadAiProvider((
      imagePath: widget.capture.imagePath,
      accountId: widget.capture.consumerId,
    )));

    ref.listen(meterReadAiProvider((imagePath: widget.capture.imagePath, accountId: widget.capture.consumerId)), (previous, next) {
      next.whenOrNull(
        data: (result) {
          if (!mounted) return;
          _aiResult = result;
          // Auto-suggest may prefill, but it does NOT enable continuation until
          // the officer explicitly confirms or edits the value.
          if (result.autoSuggest && result.reading != null && _readingController.text.isEmpty) {
            _programmaticTextChange = true;
            _readingController.text = result.reading!;
            _programmaticTextChange = false;
          }
          setState(() {});
        },
        error: (error, _) {
          if (!mounted) return;
          _aiFailure = error is ApiException ? error.displayMessage : 'Automatic reading unavailable. Enter the reading manually.';
          setState(() {});
        },
      );
    });

    final result = _aiResult;
    final loading = aiAsync.isLoading && _aiFailure == null && result == null;

    return Scaffold(
      appBar: AppBar(title: const Text('Verify Meter Reading')),
      body: Column(
        children: [
          SizedBox(height: 220, width: double.infinity, child: CapturedImage(imagePath: widget.capture.imagePath, fit: BoxFit.cover)),
          const Divider(height: 1),
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(AppSpacing.md),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                if (result != null && result.retakeAdvised && !_retakeDismissed) ...[
                  _RetakeCard(
                    message: result.retakeMessage ?? 'The photo may be hard to read. Retake it if you can.',
                    retakesUsed: ref.watch(retakeCountProvider(widget.capture.consumerId)),
                    onRetake: () {
                      ref.read(retakeCountProvider(widget.capture.consumerId).notifier).state++;
                      ref.read(cameraControllerProvider(widget.capture.consumerId).notifier).retake();
                      context.pop(); // back to the live camera
                    },
                    onKeep: () => setState(() => _retakeDismissed = true),
                  ),
                  const SizedBox(height: AppSpacing.md),
                ],
                _AiStatusCard(loading: loading, result: result, failure: _aiFailure),
                const SizedBox(height: AppSpacing.lg),
                Text('Meter Reading', style: Theme.of(context).textTheme.titleMedium),
                const SizedBox(height: AppSpacing.sm),
                TextField(
                  controller: _readingController,
                  autofocus: true,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'^\d{0,8}\.?\d{0,2}'))],
                  style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
                  decoration: const InputDecoration(hintText: 'Type the reading shown on the meter'),
                ),
                const SizedBox(height: AppSpacing.xs),
                Text('Check the digits against the captured photo. AI is only a suggestion; the officer’s confirmed reading is submitted.', style: Theme.of(context).textTheme.bodySmall),
                if (result?.reading != null && result!.needsConfirmation && !_suggestionUsed) ...[
                  const SizedBox(height: AppSpacing.md),
                  OutlinedButton.icon(onPressed: _useSuggestion, icon: const Icon(Icons.check), label: Text('Use AI suggestion: ${result.reading}')),
                ],
                if (result?.autoSuggest == true && !_officerConfirmed) ...[
                  const SizedBox(height: AppSpacing.md),
                  OutlinedButton.icon(onPressed: _useSuggestion, icon: const Icon(Icons.verified_user_outlined), label: Text('Confirm suggested reading: ${result!.reading}')),
                ],
              ]),
            ),
          ),
          SafeArea(top: false, child: Padding(padding: const EdgeInsets.all(AppSpacing.md), child: SizedBox(width: double.infinity, child: ElevatedButton(
            onPressed: _validReading && _officerConfirmed ? () => context.push(AppRoutes.submitReading, extra: SubmitReadingArgs(capture: widget.capture, reading: _readingController.text.trim())) : null,
            child: const Text('CONFIRM & CONTINUE'),
          )))),
        ],
      ),
    );
  }
}

/// Retake advice from the photo check. Never blocks: "Use this photo" always works,
/// and after [maxRetakeAdvice] retakes the card stops offering another retake.
class _RetakeCard extends StatelessWidget {
  final String message;
  final int retakesUsed;
  final VoidCallback onRetake;
  final VoidCallback onKeep;
  const _RetakeCard({required this.message, required this.retakesUsed, required this.onRetake, required this.onKeep});

  @override
  Widget build(BuildContext context) {
    final canRetake = retakesUsed < maxRetakeAdvice;
    return Card(
      color: Colors.orange.withOpacity(.10),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.camera_alt_outlined, color: Colors.orange),
            const SizedBox(width: AppSpacing.sm),
            Expanded(child: Text(message, style: const TextStyle(fontWeight: FontWeight.w600))),
          ]),
          if (!canRetake) ...[
            const SizedBox(height: AppSpacing.xs),
            const Text('Several retakes already: carry on and type the reading from the meter.'),
          ],
          const SizedBox(height: AppSpacing.sm),
          Row(children: [
            if (canRetake) ...[
              Expanded(child: ElevatedButton.icon(onPressed: onRetake, icon: const Icon(Icons.refresh), label: const Text('RETAKE PHOTO'))),
              const SizedBox(width: AppSpacing.sm),
            ],
            Expanded(child: OutlinedButton(onPressed: onKeep, child: const Text('USE THIS PHOTO'))),
          ]),
        ]),
      ),
    );
  }
}

class _AiStatusCard extends StatelessWidget {
  final bool loading;
  final MeterReadAiResult? result;
  final String? failure;
  const _AiStatusCard({required this.loading, required this.result, required this.failure});

  @override
  Widget build(BuildContext context) {
    if (loading) {
      return const Card(child: Padding(padding: EdgeInsets.all(AppSpacing.md), child: Row(children: [SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)), SizedBox(width: AppSpacing.md), Expanded(child: Text('Reading meter photo… You can continue manually if this takes too long.'))])));
    }
    if (failure != null || result == null) {
      return Card(color: Colors.orange.withOpacity(.08), child: Padding(padding: const EdgeInsets.all(AppSpacing.md), child: Row(children: [const Icon(Icons.info_outline, color: Colors.orange), const SizedBox(width: AppSpacing.sm), Expanded(child: Text(failure ?? 'Automatic reading unavailable. Enter the reading manually.'))])));
    }
    final r = result!;
    final isAuto = r.autoSuggest;
    final isNeeds = r.needsConfirmation && r.reading != null;
    final color = isAuto ? Colors.green : isNeeds ? Colors.orange : Colors.blueGrey;
    final title = isAuto ? 'AI suggestion — verify every digit' : isNeeds ? 'AI candidate — confirmation required' : 'Manual reading required';
    final reasonText = r.reasons.isEmpty ? (r.qualityLabel == 'clear' ? 'Photo processed.' : 'Photo quality: ${r.qualityLabel}') : r.reasons.map(_friendlyReason).join(' · ');
    return Card(color: color.withOpacity(.08), child: Padding(padding: const EdgeInsets.all(AppSpacing.md), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [Icon(isAuto ? Icons.check_circle_outline : Icons.warning_amber_rounded, color: color), const SizedBox(width: AppSpacing.sm), Expanded(child: Text(title, style: TextStyle(fontWeight: FontWeight.w600, color: color)))]),
      const SizedBox(height: AppSpacing.xs), Text(reasonText),
      if (r.reading != null) ...[const SizedBox(height: AppSpacing.sm), Text('Candidate: ${r.reading}', style: Theme.of(context).textTheme.titleLarge)],
      if (r.manualRequired) const SizedBox(height: AppSpacing.xs),
      if (r.manualRequired) const Text('No usable automatic reading was returned. Please type it from the meter.'),
      const SizedBox(height: AppSpacing.xs),
      Text('Model: ${r.modelVersion}', style: Theme.of(context).textTheme.bodySmall),
      if (r.warnings.isNotEmpty) Text(r.warnings.map(_friendlyReason).join(' · '), style: Theme.of(context).textTheme.bodySmall),
    ])));
  }

  static String _friendlyReason(String code) {
    const map = {
      'drum_counter_not_supported': 'Mechanical drum counter is not supported',
      'display_type_unlit_lcd': 'Display is faint/unlit',
      'low_detector_confidence': 'Display detection is uncertain',
      'low_reader_confidence': 'Digits are uncertain',
      'crop_variants_disagree': 'Crop readings disagree',
      'blurry_display': 'Display is blurry',
      'glare': 'Glare detected',
      'no_display_detected': 'No display detected',
      'unreadable_display': 'Display could not be read',
      'multiple_displays_disagree': 'Multiple displays disagree',
      'possible_partial_reading': 'Possible partial reading',
      'severe_blur': 'Photo is too blurry',
      'inference_failed': 'AI inference failed',
      'display_type_unknown': 'Display type unclear',
      'image_too_small': 'Photo is too small',
    };
    return map[code] ?? code.replaceAll('_', ' ');
  }
}
