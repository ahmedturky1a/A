import 'dart:async';
import 'dart:io';

import '../core/api.dart';
import '../core/upload_source.dart';
import 'engine.dart';
import 'media_tools.dart';
import 'planner.dart';
import 'speech.dart';
import 'store.dart';

/// The app's server, running inside the app on the phone. It answers the same paths as the real server,
/// so the screens work the same way with or without one. Files stay in the app's own folder, video is
/// made with the phone's processor (FFmpeg) and narration with the phone's own voices.
class LocalBackend {
  LocalBackend({required this.root, required this.tools, required this.speech, required this.lang,
      this.paint = true});

  /// The app's own folder on the phone (found once, the first time it is needed).
  final Future<Directory> Function() root;
  late final LocalStore store;
  final MediaTools tools;
  final Speech speech;
  final String Function() lang;
  final bool paint;
  late final Engine engine;
  Future<void>? _ready;
  final _queue = <String>[];
  bool _working = false;

  /// The last job the engine finished, for tests.
  Future<void> idle() async {
    while (_working || _queue.isNotEmpty) {
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
  }

  Future<void> ready() => _ready ??= () async {
        store = LocalStore(Directory('${(await root()).path}/studio'));
        engine = Engine(store: store, tools: tools, speech: speech, lang: lang, paint: paint);
        await store.load();
        // a job that was running when the app was closed can't go on: mark it so it can be retried
        var changed = false;
        for (final j in store.table('jobs')) {
          if (j['status'] == 'running' || j['status'] == 'queued') {
            j
              ..['status'] = 'failed'
              ..['error'] = {'message': _t('انقطع لأن التطبيق انغلق. اضغط "إعادة" حتى يكمل.', 'Stopped because the app was closed. Tap Retry.')};
            final p = store.find('projects', j['project_id']);
            if (p != null && p['status'] == 'producing') p['status'] = 'failed';
            changed = true;
          }
        }
        if (changed) await store.save();
      }();

  String _t(String ar, String en) => lang() == 'ar' ? ar : en;

  ApiException _notFound() => ApiException(404, 'not_found', _t('غير موجود', 'Not found'));

  Map<String, dynamic> profile(String name) => {
        'id': 'local',
        'email': '',
        'full_name': name,
        'is_guest': false,
        'local': true,
        'email_verified': true,
        'locale': lang(),
      };

  Future<dynamic> handle(String method, String path, {Map<String, dynamic>? query, Object? body}) async {
    await ready();
    final q = query ?? const {};
    final b = body is Map ? Map<String, dynamic>.from(body) : <String, dynamic>{};
    final seg = path.split('?').first.split('/').where((e) => e.isNotEmpty).toList();
    String at(int i) => i < seg.length ? seg[i] : '';

    switch (at(0)) {
      case 'users':
        return profile('');
      case 'analytics':
        return _dashboard();
      case 'billing':
        return _usage();
      case 'providers':
        return {
          'providers': [
            {'id': 'device_ffmpeg', 'name': _t('معالج الهاتف (FFmpeg)', 'Phone processor (FFmpeg)'), 'configured': true, 'missing': []},
            {'id': 'device_tts', 'name': _t('أصوات الهاتف', 'Phone voices'), 'configured': true, 'missing': []},
          ],
        };
      case 'auth':
        if (at(1) == 'sessions') return [];
        return null;
      case 'projects':
        return _projects(method, seg, q, b);
      case 'media':
        return _media(method, seg, q);
      case 'jobs':
        return _jobs(method, seg, q);
    }
    throw _notFound();
  }

  // ------------------------------------------------------------------ projects

  Map<String, dynamic> _project(String id) => store.find('projects', id) ?? (throw _notFound());

  Future<dynamic> _projects(String method, List<String> seg, Map q, Map<String, dynamic> b) async {
    if (seg.length == 1) {
      if (method == 'POST') {
        final l = '${(b['settings'] as Map?)?['language'] ?? lang()}';
        final p = store.insert('projects', {
          'name': '${b['name'] ?? ''}'.trim(),
          'project_type': b['project_type'] ?? 'new_video',
          'mode': b['mode'] ?? 'professional',
          'status': 'draft',
          'request_text': '',
          'settings': {...defaultSettings(l), ...?(b['settings'] as Map?)},
          'updated_at': LocalStore.now(),
        });
        await store.save();
        return p;
      }
      final items = [...store.table('projects')]..sort((a, c) => '${c['updated_at']}'.compareTo('${a['updated_at']}'));
      return {'items': items.take(int.tryParse('${q['limit'] ?? 100}') ?? 100).toList(), 'next_cursor': null};
    }
    final p = _project(seg[1]);
    final pid = p['id'] as String;
    final sub = seg.length > 2 ? seg[2] : '';
    switch (sub) {
      case '':
        if (method == 'PATCH') {
          if (b.containsKey('request_text')) p['request_text'] = b['request_text'];
          if (b['settings'] is Map) p['settings'] = {...p['settings'] as Map, ...b['settings'] as Map};
          if (b['name'] != null) p['name'] = b['name'];
          p['updated_at'] = LocalStore.now();
          await store.save();
        } else if (method == 'DELETE') {
          store.remove('projects', pid);
          await store.save();
          return null;
        }
        return p;
      case 'plan':
        if (seg.length > 3 && seg[3] == 'approve') {
          final draft = p['draft_plan'] ?? rulePlan(p, p['settings'] as Map, _mediaOf(pid));
          engine.version(pid, 'plan', draft, note: _t('خطة موافق عليها', 'Approved plan'));
          p['status'] = 'planned';
          await store.save();
          return {'ok': true};
        }
        final plan = rulePlan(p, p['settings'] as Map, _mediaOf(pid));
        p['draft_plan'] = plan;
        await store.save();
        return {
          'plan': plan,
          'estimate': {'credits': 0},
          'agents': [
            {'id': 'device', 'name': _t('مخطط الهاتف', 'Phone planner')},
          ],
          'source': 'rules',
        };
      case 'produce':
        return _newJob(p, 'produce', useApproved: b['use_approved_plan'] == true);
      case 'revise':
        return _newJob(p, 'revise', useApproved: engine.latest(pid, 'plan') != null,
            patch: Map<String, dynamic>.from(b['settings_patch'] as Map? ?? {}));
      case 'memory':
        final latest = <String, dynamic>{};
        for (final k in ['plan', 'script', 'storyboard', 'timeline', 'render', 'quality_report']) {
          final v = engine.latest(pid, k);
          if (v != null) latest[k] = {'id': v['id'], 'version_no': v['version_no'], 'data': v['data']};
        }
        return {'project': p, 'latest': latest};
      case 'versions':
        if (seg.length > 4 && seg[4] == 'restore') {
          final v = store.find('versions', seg[3]) ?? (throw _notFound());
          engine.version(pid, v['kind'], v['data'], note: _t('استرجاع النسخة ${v['version_no']}', 'Restored v${v['version_no']}'));
          await store.save();
          return {'ok': true};
        }
        final vs = store.table('versions').where((v) => v['project_id'] == pid).toList()
          ..sort((a, c) => '${c['created_at']}'.compareTo('${a['created_at']}'));
        return [for (final v in vs) {for (final e in v.entries) if (e.key != 'data') e.key: e.value}];
      case 'deliverables':
        return [
          for (final m in store.table('media').reversed)
            if (m['project_id'] == pid && m['kind'] == 'deliverable' && File('${m['path']}').existsSync()) m,
        ];
    }
    throw _notFound();
  }

  List<Map<String, dynamic>> _mediaOf(String pid) =>
      store.table('media').where((m) => m['project_id'] == pid && m['status'] == 'ready').toList();

  Future<Map<String, dynamic>> _newJob(Map<String, dynamic> p, String kind,
      {bool useApproved = false, Map<String, dynamic>? patch}) async {
    final busy = store.table('jobs').any((j) => j['project_id'] == p['id'] && (j['status'] == 'running' || j['status'] == 'queued'));
    if (busy) throw ApiException(409, 'job_running', _t('في فيديو قيد الإنتاج لهذا المشروع.', 'This project is already being made.'));
    final job = store.insert('jobs', {
      'project_id': p['id'],
      'kind': kind,
      'status': 'queued',
      'stage': null,
      'progress': 0.0,
      'cost_credits': 0,
      'cost_estimate_credits': 0,
      'message': '',
      'use_approved_plan': useApproved,
      'settings_patch': patch ?? {},
      'stages': [
        for (final n in stageNames) {'name': n, 'label': stageLabel(lang(), n), 'status': 'pending', 'error': null},
      ],
      'result': {'warnings': []},
    });
    p['status'] = 'producing';
    p['updated_at'] = LocalStore.now();
    await store.save();
    _enqueue(job['id'] as String);
    return job;
  }

  void _enqueue(String id) {
    _queue.add(id);
    if (_working) return;
    _working = true;
    () async {
      try {
        while (_queue.isNotEmpty) {
          final next = _queue.removeAt(0);
          final j = store.find('jobs', next);
          if (j == null || j['status'] != 'queued') continue;
          await engine.run(next);
        }
      } finally {
        _working = false;
      }
    }();
  }

  // ------------------------------------------------------------------ jobs

  Future<dynamic> _jobs(String method, List<String> seg, Map q) async {
    if (seg.length == 1) {
      var items = [...store.table('jobs')];
      if (q['project_id'] != null) items = items.where((j) => j['project_id'] == q['project_id']).toList();
      items.sort((a, c) => '${c['created_at']}'.compareTo('${a['created_at']}'));
      return {'items': items.take(int.tryParse('${q['limit'] ?? 50}') ?? 50).toList(), 'next_cursor': null};
    }
    final j = store.find('jobs', seg[1]) ?? (throw _notFound());
    final sub = seg.length > 2 ? seg[2] : '';
    switch (sub) {
      case '':
        return j;
      case 'events':
        return [
          for (final e in store.table('events'))
            if (e['job_id'] == j['id']) {'at': e['at'], 'level': e['level'], 'message': e['message']},
        ];
      case 'cancel':
        if (j['status'] == 'queued') {
          _queue.remove(j['id']);
          j
            ..['status'] = 'cancelled'
            ..['error'] = {'message': _t('انلغى', 'Cancelled')};
          final p = store.find('projects', j['project_id']);
          if (p != null) p['status'] = 'draft';
          await store.save();
        } else if (j['status'] == 'running') {
          await engine.cancel(j['id']);
        }
        return j;
      case 'retry':
        if (j['status'] != 'failed' && j['status'] != 'cancelled') return j;
        for (final s in j['stages'] as List) {
          s
            ..['status'] = 'pending'
            ..['error'] = null;
        }
        j
          ..['status'] = 'queued'
          ..['progress'] = 0.0
          ..['error'] = null
          ..['stage'] = null;
        final p = store.find('projects', j['project_id']);
        if (p != null) p['status'] = 'producing';
        await store.save();
        _enqueue(j['id']);
        return j;
    }
    throw _notFound();
  }

  // ------------------------------------------------------------------ media

  Future<dynamic> _media(String method, List<String> seg, Map q) async {
    if (seg.length == 1) {
      var items = store.table('media').where((m) => m['status'] == 'ready').toList();
      if (q['kind'] != null && '${q['kind']}'.isNotEmpty) items = items.where((m) => m['kind'] == q['kind']).toList();
      if (q['project_id'] != null) items = items.where((m) => m['project_id'] == q['project_id']).toList();
      items = items.reversed.toList();
      return {'items': items.take(int.tryParse('${q['limit'] ?? 100}') ?? 100).toList(), 'next_cursor': null};
    }
    final m = store.find('media', seg[1]) ?? (throw _notFound());
    final sub = seg.length > 2 ? seg[2] : '';
    if (method == 'DELETE') {
      try {
        File('${m['path']}').deleteSync();
      } catch (_) {}
      store.remove('media', m['id']);
      await store.save();
      return null;
    }
    if (sub == 'download-url') return {'url': Uri.file('${m['path']}').toString(), 'path': m['path']};
    return m;
  }

  /// Copies a picked file into the app's folder and reads its length and size with FFprobe.
  Future<Map<String, dynamic>> importFile(UploadSource src,
      {String? kind, String? projectId, void Function(double, String)? onProgress}) async {
    await ready();
    final k = kind ?? kindFor(src.name);
    final id = LocalStore.newId();
    final safe = src.name.replaceAll(RegExp(r'[/\\]'), '_');
    final out = File('${store.dir('media').path}/${id}_$safe');
    final sink = out.openWrite();
    const chunk = 4 * 1024 * 1024;
    try {
      for (var s = 0; s < src.size; s += chunk) {
        final e = s + chunk > src.size ? src.size : s + chunk;
        sink.add(await src.read(s, e));
        onProgress?.call(src.size == 0 ? 1 : e / src.size * 0.95, 'copy');
      }
    } finally {
      await sink.close();
    }
    final row = <String, dynamic>{
      'id': id,
      'kind': k,
      'filename': src.name,
      'path': out.path,
      'mime': src.mime,
      'size_bytes': out.lengthSync(),
      'project_id': projectId,
      'status': 'ready',
      'source': 'upload',
      'meta': {},
    };
    if (k == 'video' || k == 'image' || k == 'audio') {
      try {
        final info = await tools.probe(out.path);
        row
          ..['width'] = info.width
          ..['height'] = info.height
          ..['duration_seconds'] = k == 'image' ? null : info.duration;
      } catch (_) {
        try {
          out.deleteSync();
        } catch (_) {}
        throw ApiException(422, 'unreadable', _t('ما گدرت أقرا الملف ${src.name}.', 'Could not read ${src.name}.'));
      }
    }
    store.insert('media', row);
    await store.save();
    onProgress?.call(1, 'done');
    return row;
  }

  // ------------------------------------------------------------------ numbers

  int _storage() {
    var n = 0;
    for (final m in store.table('media')) {
      n += (m['size_bytes'] as num? ?? 0).toInt();
    }
    return n;
  }

  double _renderSeconds() {
    var s = 0.0;
    for (final j in store.table('jobs')) {
      if (j['status'] == 'succeeded') s += ((j['result'] as Map?)?['render_seconds'] as num? ?? 0).toDouble();
    }
    return s;
  }

  Map<String, dynamic> _dashboard() {
    final ps = store.table('projects');
    final recent = [...ps]..sort((a, c) => '${c['updated_at']}'.compareTo('${a['updated_at']}'));
    return {
      'credits': {'balance': '∞', 'used_30d': 0, 'cost_usd_30d': 0},
      'projects': {
        'in_progress': ps.where((p) => p['status'] == 'producing').length,
        'completed': ps.where((p) => p['status'] == 'completed').length,
      },
      'production_minutes': (_renderSeconds() / 60).toStringAsFixed(1),
      'storage_bytes': _storage(),
      'recent_projects': recent.take(5).toList(),
    };
  }

  Map<String, dynamic> _usage() {
    final js = store.table('jobs');
    return {
      'credit_balance': '∞',
      'credits_used': 0,
      'estimated_cost_usd': 0,
      'render_seconds': _renderSeconds().round(),
      'storage_bytes': _storage(),
      'jobs_succeeded': js.where((j) => j['status'] == 'succeeded').length,
      'jobs_failed': js.where((j) => j['status'] == 'failed').length,
    };
  }
}
