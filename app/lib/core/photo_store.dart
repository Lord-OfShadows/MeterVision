import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show MissingPluginException;
import 'package:path_provider/path_provider.dart';

/// Keeps captured meter photos in the app's private documents directory.
///
/// `camera` writes pictures to a temporary/cache location that the OS may
/// clear at any time. A draft can sit in the offline queue for days, so the
/// photo is copied here at capture time, named after the draft's
/// client_reading_id, and only deleted once the reading, the photo upload
/// and server-side OCR have all completed (or the officer discards the
/// draft).
class PhotoStore {
  static const String folderName = 'meter_photos';

  Directory? _cached;

  Future<Directory> _directory() async {
    final cached = _cached;
    if (cached != null) return cached;

    final base = await getApplicationDocumentsDirectory();
    final dir = Directory('${base.path}${Platform.pathSeparator}$folderName');
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    _cached = dir;
    return dir;
  }

  /// Copies [sourcePath] into the photo folder as `<clientReadingId>.<ext>`
  /// and returns the new path. If the copy fails (for example the device is
  /// out of space) the original path is returned so the capture is not lost;
  /// the upload step reports a clear error if that file later disappears.
  Future<String> persist(String sourcePath, String clientReadingId) async {
    try {
      final dir = await _directory();
      final dot = sourcePath.lastIndexOf('.');
      final ext = dot >= 0 && dot > sourcePath.lastIndexOf(Platform.pathSeparator)
          ? sourcePath.substring(dot)
          : '.jpg';
      final target = '${dir.path}${Platform.pathSeparator}$clientReadingId$ext';

      await File(sourcePath).copy(target);
      await _deleteQuietly(sourcePath);
      return target;
    } on FileSystemException catch (e) {
      debugPrint('PhotoStore.persist failed, keeping camera path: ${e.message}');
      return sourcePath;
    } on MissingPluginException catch (e) {
      debugPrint('PhotoStore unavailable on this platform: ${e.message}');
      return sourcePath;
    }
  }

  /// Deletes a photo, but only if it lives inside the photo folder - never
  /// anything else on the device.
  Future<void> delete(String path) async {
    final dir = await _directory();
    if (!path.startsWith(dir.path)) return;
    await _deleteQuietly(path);
  }

  /// Retention rule: removes photos older than [olderThan] that no queued
  /// draft references. Never touches a photo a pending draft still needs.
  Future<int> purgeOrphans(
    Set<String> referencedPaths, {
    Duration olderThan = const Duration(days: 30),
  }) async {
    final dir = await _directory();
    final cutoff = DateTime.now().subtract(olderThan);
    var removed = 0;

    await for (final entity in dir.list()) {
      if (entity is! File || referencedPaths.contains(entity.path)) continue;
      final modified = await entity.lastModified();
      if (modified.isBefore(cutoff)) {
        await _deleteQuietly(entity.path);
        removed++;
      }
    }
    return removed;
  }

  Future<void> _deleteQuietly(String path) async {
    try {
      final file = File(path);
      if (await file.exists()) await file.delete();
    } on FileSystemException catch (e) {
      // Not fatal: at worst an orphaned file remains for purgeOrphans.
      debugPrint('PhotoStore: could not delete $path: ${e.message}');
    }
  }
}
