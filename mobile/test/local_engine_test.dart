/// Makes real videos with the on-phone engine, using the computer's ffmpeg in place of the phone's.
library;

import 'dart:io';

import 'package:ccs_mobile/core/xfile_source.dart';
import 'package:ccs_mobile/local/local_backend.dart';
import 'package:ccs_mobile/local/media_tools.dart';
import 'package:ccs_mobile/local/speech.dart';
import 'package:ccs_mobile/local/store.dart';
import 'package:cross_file/cross_file.dart';
import 'package:flutter_test/flutter_test.dart';

class _NoVoice implements Speech {
  @override
  Future<bool> toFile(String text, String lang, String path) async => false;
}

Future<XFileSource> _src(String path) async {
  final f = File(path);
  return XFileSource(XFile(path), path.split('/').last, await f.length());
}

Future<(LocalBackend, Directory, ProcessMediaTools)> _backend({Speech? speech, Directory? dir}) async {
  final d = dir ?? await Directory.systemTemp.createTemp('ccs_local');
  final tools = ProcessMediaTools();
  final be = LocalBackend(root: () async => d, tools: tools, speech: speech ?? ToneSpeech(tools.ffmpeg), lang: () => 'ar');
  return (be, d, tools);
}

Future<Map<String, dynamic>> _produce(LocalBackend be, ProcessMediaTools tools, Directory d,
    {bool withMedia = true, String aspect = '9:16', bool approve = true}) async {
  final p = await be.handle('POST', '/projects', body: {
    'name': 'عيادة الأمل',
    'project_type': 'new_video',
    'mode': 'professional',
    'settings': {'language': 'ar'},
  });
  final id = p['id'];
  if (withMedia) {
    final clip = '${d.path}/clip.mp4';
    final img = '${d.path}/photo.png';
    await tools.ffmpeg(['-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=25:duration=4', '-f', 'lavfi', '-i',
        'sine=frequency=300:duration=4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', clip]);
    await tools.ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=size=800x600', '-frames:v', '1', img]);
    final m1 = await be.importFile(await _src(clip), projectId: id);
    expect(m1['duration_seconds'], closeTo(4, 0.3));
    await be.importFile(await _src(img), projectId: id);
  }
  await be.handle('PATCH', '/projects/$id', body: {
    'request_text': 'أهلاً بكم في عيادة الأمل. نقدم لكم أفضل رعاية للأسنان. احجز موعدك اليوم.',
    'settings': {'duration_seconds': 12, 'aspect_ratio': aspect, 'quality': '720p', 'music_mood': 'uplifting'},
  });
  final plan = await be.handle('POST', '/projects/$id/plan', body: {'instructions': ''});
  expect((plan['plan']['scenes'] as List), isNotEmpty);
  if (approve) await be.handle('POST', '/projects/$id/plan/approve');
  final job = await be.handle('POST', '/projects/$id/produce', body: {'use_approved_plan': approve});
  await be.idle();
  final j = await be.handle('GET', '/jobs/${job['id']}');
  final events = await be.handle('GET', '/jobs/${job['id']}/events');
  return {'project_id': id, 'job': j, 'events': events};
}

void main() {
  final hasFfmpeg = Process.runSync('which', ['ffmpeg']).exitCode == 0;

  testWidgets('a whole video is made on the phone: plan, voice, Arabic text, scenes, music and checks', (t) async {
    await t.runAsync(() async {
      final (be, d, tools) = await _backend();
      final r = await _produce(be, tools, d);
      final j = r['job'];
      expect(j['status'], 'succeeded', reason: '${r['events']}');
      expect([for (final s in j['stages']) s['status']], everyElement(anyOf('succeeded', 'skipped')));
      final pid = r['project_id'];
      final dl = await be.handle('GET', '/projects/$pid/deliverables') as List;
      expect(dl, hasLength(1));
      final info = await tools.probe(dl.first['path']);
      expect((info.width, info.height), (720, 1280));
      expect(info.hasAudio, isTrue);
      expect(info.duration, greaterThan(9.5));
      File(dl.first['path']).copySync('/tmp/local_out.mp4');
      final mem = await be.handle('GET', '/projects/$pid/memory');
      expect((mem['latest'] as Map).keys, containsAll(['plan', 'script', 'storyboard', 'timeline', 'render', 'quality_report']));
      expect(mem['latest']['quality_report']['data']['passed'], isTrue);
      expect(mem['project']['status'], 'completed');
      final dash = await be.handle('GET', '/analytics/dashboard');
      expect(dash['projects']['completed'], 1);
      // the work folder is cleaned up, the finished file stays
      expect(Directory('${d.path}/studio/work/${j['id']}').existsSync(), isFalse);
    });
  }, skip: !hasFfmpeg, timeout: const Timeout(Duration(minutes: 4)));

  test('without a voice on the phone the video is still made, with a warning and no voice-over', () async {
    final (be, d, tools) = await _backend(speech: _NoVoice());
    // graphics would need Flutter's drawing engine, which a plain test doesn't have
    final be2 = LocalBackend(root: () async => d, tools: tools, speech: _NoVoice(), lang: () => 'en', paint: false);
    final r = await _produce(be2, tools, d, withMedia: false, aspect: '16:9', approve: false);
    final j = r['job'];
    expect(j['status'], 'succeeded', reason: '${r['events']}');
    expect((j['result']['warnings'] as List).join(), contains('voice'));
    final dl = await be2.handle('GET', '/projects/${r['project_id']}/deliverables') as List;
    final info = await tools.probe(dl.first['path']);
    expect((info.width, info.height), (1280, 720));
    expect(info.hasAudio, isTrue);
    expect(be, isNotNull);
  }, skip: !hasFfmpeg, timeout: const Timeout(Duration(minutes: 3)));

  test('a job that was running when the app closed is marked failed and can be retried', () async {
    final d = await Directory.systemTemp.createTemp('ccs_local');
    final store = LocalStore(Directory('${d.path}/studio'));
    await store.load();
    final p = store.insert('projects', {'name': 'x', 'status': 'producing', 'settings': {}});
    store.insert('jobs', {'project_id': p['id'], 'status': 'running', 'stages': [], 'kind': 'produce'});
    await store.save();
    await store.flush();
    final (be, _, _) = await _backend(dir: d);
    final jobs = (await be.handle('GET', '/jobs'))['items'] as List;
    expect(jobs.single['status'], 'failed');
    expect(jobs.single['error']['message'], isNotEmpty);
    final proj = await be.handle('GET', '/projects/${p['id']}');
    expect(proj['status'], 'failed');
  });

  test('projects, settings and media are kept on the phone between launches', () async {
    final (be, d, _) = await _backend();
    final p = await be.handle('POST', '/projects', body: {'name': 'محفوظ', 'settings': {'language': 'ar'}});
    await be.handle('PATCH', '/projects/${p['id']}', body: {'request_text': 'نص', 'settings': {'fps': 24}});
    await be.store.flush();
    final (again, _, _) = await _backend(dir: d);
    final list = (await again.handle('GET', '/projects'))['items'] as List;
    expect(list.single['name'], 'محفوظ');
    expect(list.single['request_text'], 'نص');
    expect(list.single['settings']['fps'], 24);
    expect(list.single['settings']['aspect_ratio'], '9:16');
    expect(await again.handle('GET', '/auth/sessions'), isEmpty);
    expect((await again.handle('GET', '/billing/usage'))['credit_balance'], '∞');
  });
}
