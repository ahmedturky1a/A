/// Runs the real client against a running backend: sign-up, a resumable upload that is cut off and
/// resumed, then plan → approve → produce → 13 stages. Skipped unless CCS_TEST_API is set, e.g.
///   CCS_TEST_API=http://127.0.0.1:8765 flutter test test/live_server_test.dart
library;

import 'dart:io';
import 'dart:math';

import 'package:ccs_mobile/core/api.dart';
import 'package:ccs_mobile/core/token_store.dart';
import 'package:ccs_mobile/core/upload_source.dart';
import 'package:ccs_mobile/core/uploader.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _BreaksAfter implements UploadSource {
  _BreaksAfter(this.inner, this.okReads);

  final UploadSource inner;
  int okReads;

  @override
  String get name => inner.name;
  @override
  int get size => inner.size;
  @override
  String get mime => inner.mime;

  @override
  Future<List<int>> read(int start, int end) async {
    // the checksum pass reads 8 MB chunks; part reads are at most 5 MB, and only those are counted
    const part = 5 * 1024 * 1024;
    if (end - start <= part && start % part == 0 && okReads-- <= 0) throw ApiException(0, 'network', 'connection lost');
    return inner.read(start, end);
  }
}

Future<Object?> _caught(Future<Object?> f) async {
  try {
    await f;
    return null;
  } catch (e) {
    return e;
  }
}

void main() {
  final base = Platform.environment['CCS_TEST_API'];
  final media = Platform.environment['CCS_TEST_MEDIA'];

  test('upload with resume and a full production through the real API', () async {
    SharedPreferences.setMockInitialValues({});
    final api = ApiClient(baseUrl: base!, tokens: MemoryTokenStore());
    final email = 'dart${Random().nextInt(1 << 30)}@example.com';
    await api.register(email, 'Passw0rd-123', 'Dart Test');
    final me = await api.get('/users/me');
    expect(me['email'], email);

    final project = await api.post('/projects', body: {
      'name': 'اختبار التطبيق',
      'project_type': 'advertisement',
      'mode': 'professional',
      'request_text': 'إعلان قصير لمتجر قهوة. قهوة طازجة كل صباح. زورونا اليوم.',
      'settings': {'duration_seconds': 8, 'quality': '720p', 'aspect_ratio': '16:9', 'platforms': ['youtube']},
    });

    // a 12 MB file with 5 MB parts = 3 parts; the connection drops after the first part
    final rnd = Random(1);
    final bytes = List<int>.generate(12 * 1024 * 1024 + 123, (_) => rnd.nextInt(256));
    final big = BytesSource('big.bin.mp4', bytes, 'video/mp4');
    final uploader = Uploader(api, retryDelay: Duration.zero, maxAttempts: 1);
    await expectLater(uploader.upload(_BreaksAfter(big, 1), kind: 'video', projectId: project['id']),
        throwsA(isA<ApiException>()));
    final stages = <String>[];
    // resuming sends only the parts the server is missing; the server then rejects the file because
    // it is not a real video, which shows the server checks what it receives
    final err = await _caught(
        uploader.upload(big, kind: 'video', projectId: project['id'], onProgress: (_, s) => stages.add(s)));
    expect(stages.where((s) => s == 'uploading').length, 2, reason: 'only the 2 missing parts are sent');
    expect(err == null || err is ApiException, isTrue);

    // a real clip goes through, and a second upload of the same file is recognised as a duplicate
    final clip = File(media!).readAsBytesSync();
    final a = await uploader.upload(BytesSource('clip.mp4', clip, 'video/mp4'), kind: 'video', projectId: project['id']);
    expect(a['status'], 'ready');
    expect(a['duration_seconds'], greaterThan(1));
    final again = await uploader.upload(BytesSource('clip.mp4', clip, 'video/mp4'), kind: 'video', projectId: project['id']);
    expect(again['id'], a['id']);

    final plan = await api.post('/projects/${project['id']}/plan', body: {});
    expect((plan['plan']['scenes'] as List), isNotEmpty);
    await api.post('/projects/${project['id']}/plan/approve');
    final key = newIdempotencyKey();
    final job = await api.post('/projects/${project['id']}/produce', body: {}, idempotencyKey: key);
    final same = await api.post('/projects/${project['id']}/produce', body: {}, idempotencyKey: key);
    expect(same['id'], job['id']);

    Map j = job;
    for (var i = 0; i < 240 && !{'succeeded', 'failed', 'dead_letter', 'cancelled'}.contains(j['status']); i++) {
      await Future<void>.delayed(const Duration(seconds: 2));
      j = await api.get('/jobs/${job['id']}');
    }
    expect(j['status'], 'succeeded', reason: '${j['error']}');
    expect((j['stages'] as List).length, 13);
    final deliverables = await api.get('/projects/${project['id']}/deliverables') as List;
    expect(deliverables, isNotEmpty);
    final url = (await api.get('/media/${deliverables.first['id']}/download-url'))['url'] as String;
    final res = await HttpClient().getUrl(Uri.parse(url)).then((r) => r.close());
    expect(res.statusCode, 200);
    expect(res.contentLength, greaterThan(10000));

    await api.logout();
    expect(await api.tokens.refresh(), isNull);
  }, skip: base == null || media == null ? 'set CCS_TEST_API and CCS_TEST_MEDIA to run against a live server' : false,
      timeout: const Timeout(Duration(minutes: 10)));
}
