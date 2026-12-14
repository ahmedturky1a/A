import 'dart:async';

import 'package:crypto/crypto.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'upload_source.dart';

typedef Progress = void Function(double fraction, String stage);

/// Resumable multipart upload:
/// 1. SHA-256 of the file (also lets the server spot a file it already has);
/// 2. /media/upload/init (with an idempotency key, so a double tap does not start two uploads);
/// 3. PUT each part to its signed URL, retrying a failed part a few times;
/// 4. if the app stopped half way, /media/upload/{id} says which parts arrived and only those that
///    are missing are sent;
/// 5. /media/upload/complete, where the server checks size and checksum and probes the media.
class Uploader {
  Uploader(this.api, {this.maxAttempts = 4, this.retryDelay = const Duration(seconds: 2)});

  final ApiClient api;
  final int maxAttempts;
  final Duration retryDelay;

  static Future<String> sha256Of(UploadSource src, {int chunk = 8 * 1024 * 1024}) async {
    final out = _DigestSink();
    final input = sha256.startChunkedConversion(out);
    for (var start = 0; start < src.size; start += chunk) {
      final end = start + chunk > src.size ? src.size : start + chunk;
      input.add(await src.read(start, end));
    }
    input.close();
    return out.value.toString();
  }

  Future<Map<String, dynamic>> upload(UploadSource src, {String? kind, String? projectId, Progress? onProgress}) async {
    if (api.useLocal && api.local != null) {
      final m = await api.local!.importFile(src, kind: kind, projectId: projectId, onProgress: onProgress);
      return Map<String, dynamic>.from(m);
    }
    onProgress?.call(0, 'checksum');
    final digest = await sha256Of(src);
    final prefs = await SharedPreferences.getInstance();
    final resumeKey = 'upload:$digest:${projectId ?? ''}';
    String? sessionId = prefs.getString(resumeKey);
    Map<String, dynamic>? status;
    if (sessionId != null) {
      try {
        status = Map<String, dynamic>.from(await api.get('/media/upload/$sessionId'));
        if (status['status'] != 'open') {
          sessionId = null;
          status = null;
        }
      } on ApiException {
        sessionId = null;
      }
    }
    int partSize;
    int total;
    Map<int, String> urls = {};
    if (sessionId == null) {
      final init = Map<String, dynamic>.from(await api.post('/media/upload/init', idempotencyKey: '$resumeKey:${newIdempotencyKey()}', body: {
        'filename': src.name,
        'size_bytes': src.size,
        'mime': src.mime,
        'kind': kind ?? kindFor(src.name),
        'project_id': projectId,
        'sha256': digest,
      }));
      if (init['duplicate_of'] != null) {
        onProgress?.call(1, 'done');
        return Map<String, dynamic>.from(await api.get('/media/${init['duplicate_of']}'));
      }
      sessionId = init['upload_session_id'] as String;
      await prefs.setString(resumeKey, sessionId);
      partSize = init['part_size'] as int;
      total = init['total_parts'] as int;
      for (final p in init['parts'] as List) {
        urls[p['number'] as int] = p['url'] as String;
      }
      status = {'missing_parts': List.generate(total, (i) => i + 1), 'total_parts': total};
    } else {
      total = status!['total_parts'] as int;
      partSize = status['part_size'] as int;
    }
    final missing = List<int>.from(status['missing_parts'] as List);
    var done = total - missing.length;
    for (var i = 0; i < missing.length; i += 100) {
      final batch = missing.sublist(i, i + 100 > missing.length ? missing.length : i + 100);
      final need = batch.where((n) => !urls.containsKey(n)).toList();
      if (need.isNotEmpty) {
        for (final p in await api.post('/media/upload/$sessionId/part-urls', body: {'parts': need}) as List) {
          urls[p['number'] as int] = p['url'] as String;
        }
      }
      for (final n in batch) {
        final start = (n - 1) * partSize;
        final end = start + partSize > src.size ? src.size : start + partSize;
        await _withRetry(() async => api.putPart(urls[n]!, await src.read(start, end)));
        done++;
        onProgress?.call(done / total * 0.95, 'uploading');
      }
    }
    onProgress?.call(0.97, 'checking');
    final asset = Map<String, dynamic>.from(await api.post('/media/upload/complete', body: {'upload_session_id': sessionId}));
    await prefs.remove(resumeKey);
    onProgress?.call(1, 'done');
    return asset;
  }

  Future<T> _withRetry<T>(Future<T> Function() f) async {
    for (var attempt = 1;; attempt++) {
      try {
        return await f();
      } on ApiException catch (e) {
        final transient = e.isNetwork || e.status >= 500 || e.status == 429;
        if (!transient || attempt >= maxAttempts) rethrow;
        await Future<void>.delayed(retryDelay * attempt);
      }
    }
  }
}

class _DigestSink implements Sink<Digest> {
  late Digest value;

  @override
  void add(Digest data) => value = data;

  @override
  void close() {}
}
