import 'dart:io';
import 'dart:math';

import 'cards.dart';
import 'media_tools.dart';
import 'planner.dart';
import 'speech.dart';
import 'store.dart';

class _Cancelled implements Exception {}

const stageNames = ['analyze', 'plan', 'voiceover', 'graphics', 'render', 'audio', 'deliver'];

const _labels = {
  'ar': {
    'analyze': 'قراءة الملفات', 'plan': 'كتابة الخطة', 'voiceover': 'التعليق الصوتي', 'graphics': 'رسم النصوص والخلفيات',
    'render': 'تركيب المشاهد', 'audio': 'الصوت والموسيقى', 'deliver': 'الفحص والتسليم',
  },
  'en': {
    'analyze': 'Reading the files', 'plan': 'Writing the plan', 'voiceover': 'Voice-over', 'graphics': 'Text and backgrounds',
    'render': 'Building the scenes', 'audio': 'Voice and music', 'deliver': 'Checking and delivering',
  },
};

String stageLabel(String lang, String name) => (_labels[lang] ?? _labels['en']!)[name] ?? name;

String _m(String lang, String ar, String en) => lang == 'ar' ? ar : en;

/// Makes the video on the phone: plan, voice, pictures, FFmpeg render, quality check and the final file.
class Engine {
  Engine({required this.store, required this.tools, required this.speech, required this.lang,
      this.paint = true});

  final LocalStore store;
  final MediaTools tools;
  final Speech speech;
  final String Function() lang;

  /// False only in tests that run without Flutter's drawing engine.
  final bool paint;
  final _cancelled = <String>{};
  final _running = <String>{};

  bool isRunning(String jobId) => _running.contains(jobId);

  Future<void> cancel(String jobId) async {
    _cancelled.add(jobId);
    if (_running.contains(jobId)) await tools.cancel();
  }

  void _event(String jobId, String message, {String level = 'info'}) {
    store.insert('events', {'job_id': jobId, 'at': LocalStore.now(), 'level': level, 'message': message});
  }

  void _check(String jobId) {
    if (_cancelled.contains(jobId)) throw _Cancelled();
  }

  Map<String, dynamic> _stage(Map job, String name) =>
      (job['stages'] as List).cast<Map<String, dynamic>>().firstWhere((s) => s['name'] == name);

  void _start(Map<String, dynamic> job, String name, double progress) {
    job['stage'] = name;
    job['progress'] = progress;
    _stage(job, name)['status'] = 'running';
    _event(job['id'], stageLabel(lang(), name));
    store.save();
  }

  void _done(Map<String, dynamic> job, String name, {String status = 'succeeded'}) {
    _stage(job, name)['status'] = status;
    store.save();
  }

  void version(String projectId, String kind, Object data, {String note = ''}) {
    final n = store.table('versions').where((v) => v['project_id'] == projectId && v['kind'] == kind).length + 1;
    store.insert('versions', {'project_id': projectId, 'kind': kind, 'version_no': n, 'data': data, 'note': note});
  }

  Map<String, dynamic>? latest(String projectId, String kind) {
    Map<String, dynamic>? best;
    for (final v in store.table('versions')) {
      if (v['project_id'] == projectId && v['kind'] == kind &&
          (best == null || (v['version_no'] as num) > (best['version_no'] as num))) {
        best = v;
      }
    }
    return best;
  }

  Future<void> run(String jobId) async {
    final job = store.find('jobs', jobId)!;
    final project = store.find('projects', job['project_id'])!;
    final pid = project['id'] as String;
    final L = lang();
    _cancelled.remove(jobId);
    _running.add(jobId);
    final work = Directory('${store.dir('work').path}/$jobId');
    if (work.existsSync()) work.deleteSync(recursive: true);
    work.createSync(recursive: true);
    final warnings = <String>[];
    job
      ..['status'] = 'running'
      ..['started_at'] = LocalStore.now()
      ..['error'] = null
      ..['message'] = '';
    project['status'] = 'producing';
    store.save();
    try {
      // ---------------------------------------------------------------- 1. read the files
      _start(job, 'analyze', 0.02);
      final patch = Map<String, dynamic>.from(job['settings_patch'] as Map? ?? {});
      if (patch.isNotEmpty) project['settings'] = {...project['settings'] as Map, ...patch};
      final s = Map<String, dynamic>.from(project['settings'] as Map);
      if (s['quality'] == '4k') {
        warnings.add(_m(L, 'الهاتف يصدّر بدقة 1080p بدل 4K حتى ما يطول التصدير.', '4K is made as 1080p on the phone.'));
      }
      final media = store.table('media')
          .where((m) => m['project_id'] == pid && m['status'] == 'ready' && (m['kind'] == 'video' || m['kind'] == 'image'))
          .toList();
      for (final m in media) {
        if (!File(m['path']).existsSync()) throw StateError(_m(L, 'الملف ${m['filename']} انحذف من الهاتف.', 'The file ${m['filename']} is missing.'));
      }
      _done(job, 'analyze');
      _check(jobId);

      // ---------------------------------------------------------------- 2. the plan
      _start(job, 'plan', 0.08);
      Map<String, dynamic> plan;
      final approved = latest(pid, 'plan');
      if (job['use_approved_plan'] == true && approved != null) {
        plan = Map<String, dynamic>.from(approved['data'] as Map);
      } else {
        plan = rulePlan(project, s, media);
        version(pid, 'plan', plan, note: _m(L, 'خطة من الهاتف', 'Plan made on the phone'));
      }
      final scenes = [for (final sc in plan['scenes'] as List) Map<String, dynamic>.from(sc as Map)];
      final byId = {for (final m in media) m['id']: m};
      for (final sc in scenes) {
        final m = byId[sc['asset_id']];
        if (sc['visual_source'] != 'graphic' && m == null) sc['visual_source'] = 'graphic';
      }
      _done(job, 'plan');
      _check(jobId);

      // ---------------------------------------------------------------- 3. voice-over
      _start(job, 'voiceover', 0.12);
      final voice = <int, (String, double)>{};
      final wantVoice = s['voiceover'] != false && scenes.any((sc) => '${sc['narration'] ?? ''}'.trim().isNotEmpty);
      if (!wantVoice) {
        _done(job, 'voiceover', status: 'skipped');
      } else {
        var noVoice = false;
        for (var i = 0; i < scenes.length && !noVoice; i++) {
          final text = '${scenes[i]['narration'] ?? ''}'.trim();
          if (text.isEmpty) continue;
          final path = '${work.path}/vo_$i.wav';
          if (await speech.toFile(text, '${s['language'] ?? L}', path)) {
            final d = (await tools.probe(path)).duration ?? 0;
            if (d > 0.1) voice[i] = (path, d);
          } else {
            noVoice = true;
          }
          job['progress'] = 0.12 + 0.13 * (i + 1) / scenes.length;
          store.save();
          _check(jobId);
        }
        if (noVoice || voice.isEmpty) {
          warnings.add(_m(L,
              'ما لگيت صوت للغة "${s['language']}" بهاتفك، فانسوى الفيديو بدون تعليق صوتي. تگدر تنزّل الصوت من إعدادات الهاتف: تحويل النص إلى كلام.',
              'This phone has no voice for "${s['language']}", so the video has no voice-over. You can add one in the phone settings under text-to-speech.'));
          voice.clear();
          _done(job, 'voiceover', status: 'skipped');
        } else {
          _done(job, 'voiceover');
        }
      }
      // a scene lasts at least as long as its spoken line
      for (final e in voice.entries) {
        final sc = scenes[e.key];
        final need = e.value.$2 + 0.6;
        if ((sc['duration'] as num) < need) sc['duration'] = double.parse(need.toStringAsFixed(2));
      }
      _check(jobId);

      // ---------------------------------------------------------------- 4. pictures for text and backgrounds
      _start(job, 'graphics', 0.27);
      final (w, h) = dimensions(s);
      final fps = (s['fps'] as num? ?? 30).toInt();
      final (c1, c2, accent) = palette('${s['style']}');
      final overlays = <int, String>{};
      final backgrounds = <int, String>{};
      for (var i = 0; i < scenes.length; i++) {
        final sc = scenes[i];
        if (!paint) continue;
        if (sc['visual_source'] == 'graphic') {
          final p = '${work.path}/bg_$i.png';
          await CardPainter.background(p, w, h, CardPainter.parse(c1), CardPainter.parse(c2), i);
          backgrounds[i] = p;
        }
        final p = '${work.path}/ov_$i.png';
        final has = await CardPainter.overlay(p, w, h,
            text: '${sc['on_screen_text'] ?? ''}',
            style: '${sc['text_style'] ?? 'none'}',
            subtitle: s['subtitles'] == false ? '' : (voice.containsKey(i) || s['voiceover'] == false ? '${sc['narration'] ?? ''}' : ''),
            accent: CardPainter.parse(accent));
        if (has) overlays[i] = p;
      }
      _done(job, 'graphics');
      _check(jobId);

      // ---------------------------------------------------------------- 5. render every scene, then join them
      _start(job, 'render', 0.32);
      final segs = <String>[];
      for (var i = 0; i < scenes.length; i++) {
        final sc = scenes[i];
        final d = (sc['duration'] as num).toDouble();
        final ds = d.toStringAsFixed(3);
        final out = '${work.path}/seg_$i.mp4';
        final args = <String>[];
        String base;
        switch (sc['visual_source']) {
          case 'upload':
            final m = byId[sc['asset_id']]!;
            args.addAll(['-ss', '${sc['src_in'] ?? 0}', '-t', ds, '-i', m['path']]);
            base = '[0:v]scale=$w:$h:force_original_aspect_ratio=increase,crop=$w:$h,setsar=1,fps=$fps,'
                'tpad=stop_mode=clone:stop_duration=$ds,trim=duration=$ds,setpts=PTS-STARTPTS,format=yuv420p[b]';
          case 'image':
            final m = byId[sc['asset_id']]!;
            final bw = ((w * 1.12) / 2).round() * 2, bh = ((h * 1.12) / 2).round() * 2;
            final x = sc['camera'] == 'zoom_out' ? '(iw-ow)*(1-t/$ds)' : '(iw-ow)*t/$ds';
            args.addAll(['-loop', '1', '-framerate', '$fps', '-t', ds, '-i', m['path']]);
            base = '[0:v]scale=$bw:$bh:force_original_aspect_ratio=increase,crop=$bw:$bh,'
                "crop=$w:$h:x='$x':y='(ih-oh)/2',setsar=1,format=yuv420p[b]";
          default:
            final bg = backgrounds[i];
            if (bg != null) {
              args.addAll(['-loop', '1', '-framerate', '$fps', '-t', ds, '-i', bg]);
              base = '[0:v]scale=$w:$h,setsar=1,format=yuv420p[b]';
            } else {
              args.addAll(['-f', 'lavfi', '-t', ds, '-i', 'color=c=${c1.replaceFirst('#', '0x')}:s=${w}x$h:r=$fps']);
              base = '[0:v]setsar=1,format=yuv420p[b]';
            }
        }
        var graph = base;
        var last = 'b';
        final ov = overlays[i];
        if (ov != null) {
          args.addAll(['-loop', '1', '-framerate', '$fps', '-t', ds, '-i', ov]);
          graph += ';[1:v]format=rgba[o];[b][o]overlay=0:0:format=auto[c]';
          last = 'c';
        }
        if (d > 1.2) {
          graph += ';[$last]fade=t=in:st=0:d=0.35,fade=t=out:st=${(d - 0.35).toStringAsFixed(3)}:d=0.35,format=yuv420p[v]';
        } else {
          graph += ';[$last]format=yuv420p[v]';
        }
        args.addAll(['-filter_complex', graph, '-map', '[v]', '-t', ds, '-r', '$fps', '-c:v', 'libx264',
            '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p', '-an', out]);
        await tools.ffmpeg(args);
        segs.add(out);
        job['progress'] = 0.32 + 0.5 * (i + 1) / scenes.length;
        store.save();
        _check(jobId);
      }
      final list = File('${work.path}/list.txt')
        ..writeAsStringSync(segs.map((p) => "file '${p.replaceAll("'", r"'\''")}'").join('\n'));
      final videoOnly = '${work.path}/video.mp4';
      await tools.ffmpeg(['-f', 'concat', '-safe', '0', '-i', list.path, '-c', 'copy', videoOnly]);
      _done(job, 'render');
      _check(jobId);

      // ---------------------------------------------------------------- 6. voice and music
      _start(job, 'audio', 0.85);
      final starts = <double>[];
      var t = 0.0;
      for (final sc in scenes) {
        starts.add(t);
        t += (sc['duration'] as num).toDouble();
      }
      final total = t;
      final ts = total.toStringAsFixed(3);
      final audio = '${work.path}/audio.wav';
      final ins = <String>[];
      final parts = <String>[];
      var n = 0;
      for (final e in voice.entries) {
        ins.addAll(['-i', e.value.$1]);
        final ms = ((starts[e.key] + 0.25) * 1000).round();
        parts.add('[$n:a]aformat=sample_rates=44100:channel_layouts=stereo,adelay=$ms:all=1[a$n]');
        n++;
      }
      if (s['music'] != false) {
        final mood = '${s['music_mood'] ?? plan['music_mood'] ?? 'calm'}';
        ins.addAll(['-f', 'lavfi', '-i', "aevalsrc='${musicExpression(mood)}':s=44100:d=$ts"]);
        final vol = voice.isEmpty ? 0.22 : 0.09;
        parts.add('[$n:a]lowpass=f=1800,aformat=sample_rates=44100:channel_layouts=stereo,volume=$vol,'
            'afade=t=in:d=1.5,afade=t=out:st=${max(0, total - 2).toStringAsFixed(2)}:d=2[a$n]');
        n++;
      }
      if (n == 0) {
        await tools.ffmpeg(['-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo', '-t', ts, audio]);
      } else {
        final labels = List.generate(n, (i) => '[a$i]').join();
        final graph = '${parts.join(';')};${labels}amix=inputs=$n:duration=longest:normalize=0,apad,atrim=0:$ts[out]';
        await tools.ffmpeg([...ins, '-filter_complex', graph, '-map', '[out]', '-t', ts, audio]);
      }
      _done(job, 'audio');
      _check(jobId);

      // ---------------------------------------------------------------- 7. final file and quality check
      _start(job, 'deliver', 0.93);
      final exports = store.dir('exports');
      final safe = '${project['name']}'.replaceAll(RegExp(r'[^\p{L}\p{N}_-]+', unicode: true), '_');
      final file = '${exports.path}/${safe}_${'${s['aspect_ratio']}'.replaceAll(':', 'x')}_${jobId.substring(0, 6)}.mp4';
      await tools.ffmpeg(['-i', videoOnly, '-i', audio, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac',
          '-b:a', '160k', '-shortest', '-movflags', '+faststart', file]);
      final info = await tools.probe(file);
      final size = File(file).lengthSync();
      final checks = <Map<String, dynamic>>[
        _qc('duration', 'timing', ((info.duration ?? 0) - total).abs() <= max(0.5, total * 0.05) ? 'pass' : 'warn',
            '${info.duration?.toStringAsFixed(1)}s / ${total.toStringAsFixed(1)}s'),
        _qc('target_duration', 'timing',
            (total - (s['duration_seconds'] as num)).abs() <= (s['duration_seconds'] as num) * 0.25 ? 'pass' : 'warn',
            '${total.toStringAsFixed(1)}s / ${s['duration_seconds']}s',
            note: _m(L, 'المدة تزيد إذا كان التعليق الصوتي أطول من المشهد', 'Scenes grow to fit the voice-over')),
        _qc('resolution', 'video', info.width == w && info.height == h ? 'pass' : 'fail', '${info.width}×${info.height}'),
        _qc('audio_track', 'audio', info.hasAudio ? 'pass' : 'fail', info.hasAudio ? 'yes' : 'no'),
        _qc('voiceover', 'audio', !wantVoice ? 'skip' : (voice.isEmpty ? 'warn' : 'pass'), '${voice.length}'),
        _qc('file_size', 'file', size > 10000 ? 'pass' : 'fail', '$size'),
      ];
      final passed = !checks.any((c) => c['status'] == 'fail');
      final asset = store.insert('media', {
        'kind': 'deliverable',
        'filename': file.split('/').last,
        'path': file,
        'mime': 'video/mp4',
        'size_bytes': size,
        'width': info.width,
        'height': info.height,
        'duration_seconds': info.duration,
        'project_id': pid,
        'status': 'ready',
        'source': 'render',
        'job_id': jobId,
        'meta': {'preset': '${s['aspect_ratio']} · ${(s['platforms'] as List? ?? []).join(', ')}'},
      });
      final storyboard = {...plan, 'scenes': scenes};
      version(pid, 'script', {'scenes': [for (final sc in scenes) {'narration': sc['narration'], 'text': sc['on_screen_text']}]});
      version(pid, 'storyboard', storyboard);
      version(pid, 'timeline', _timeline(scenes, starts, voice, w, h, fps, s['music'] != false, total));
      version(pid, 'quality_report', {'passed': passed, 'checks': checks, 'fixes': <String>[]});
      version(pid, 'render', {'asset_id': asset['id'], 'path': file});
      _done(job, 'deliver');
      job
        ..['status'] = passed ? 'succeeded' : 'failed'
        ..['progress'] = 1.0
        ..['stage'] = null
        ..['finished_at'] = LocalStore.now()
        ..['result'] = {'deliverables': [asset['id']], 'warnings': warnings, 'render_seconds': total};
      if (!passed) job['error'] = {'message': _m(L, 'فشل فحص الجودة', 'The quality check failed')};
      project['status'] = passed ? 'completed' : 'failed';
      for (final wmsg in warnings) {
        _event(jobId, wmsg, level: 'warning');
      }
      _event(jobId, _m(L, 'الفيديو جاهز', 'The video is ready'));
      try {
        work.deleteSync(recursive: true);
      } catch (_) {}
    } on _Cancelled {
      _finishFailed(job, project, 'cancelled', _m(L, 'انلغى', 'Cancelled'));
    } catch (e) {
      if (_cancelled.contains(jobId)) {
        _finishFailed(job, project, 'cancelled', _m(L, 'انلغى', 'Cancelled'));
      } else {
        final msg = e is MediaToolError ? e.message : (e is StateError ? e.message : '$e');
        _finishFailed(job, project, 'failed', msg);
        if (e is MediaToolError && e.log.isNotEmpty) _event(jobId, e.log, level: 'error');
      }
    } finally {
      _running.remove(jobId);
      _cancelled.remove(jobId);
      job['result'] = {...(job['result'] as Map? ?? {}), 'warnings': warnings};
      await store.save();
    }
  }

  void _finishFailed(Map<String, dynamic> job, Map project, String status, String message) {
    final st = job['stage'];
    if (st != null) _stage(job, st)['status'] = status == 'cancelled' ? 'cancelled' : 'failed';
    if (st != null && status == 'failed') _stage(job, st)['error'] = message;
    job
      ..['status'] = status
      ..['finished_at'] = LocalStore.now()
      ..['error'] = {'message': message};
    project['status'] = status == 'cancelled' ? 'draft' : 'failed';
    _event(job['id'], message, level: 'error');
  }

  Map<String, dynamic> _qc(String name, String category, String status, String value, {String note = ''}) =>
      {'name': name, 'category': category, 'status': status, 'value': value, 'note': note};

  Map<String, dynamic> _timeline(List<Map<String, dynamic>> scenes, List<double> starts, Map<int, (String, double)> voice,
      int w, int h, int fps, bool music, double total) {
    return {
      'width': w,
      'height': h,
      'fps': fps,
      'tracks': [
        {
          'id': 'video',
          'kind': 'video',
          'clips': [
            for (var i = 0; i < scenes.length; i++)
              {'id': 'v$i', 'type': scenes[i]['visual_source'], 'start': starts[i], 'duration': scenes[i]['duration'],
                'label': scenes[i]['purpose']},
          ],
        },
        {
          'id': 'text',
          'kind': 'text',
          'clips': [
            for (var i = 0; i < scenes.length; i++)
              if (scenes[i]['text_style'] != 'none')
                {'id': 't$i', 'text': scenes[i]['on_screen_text'], 'start': starts[i], 'duration': scenes[i]['duration']},
          ],
        },
        if (voice.isNotEmpty)
          {
            'id': 'voice',
            'kind': 'audio',
            'clips': [
              for (final e in voice.entries)
                {'id': 'vo${e.key}', 'start': starts[e.key] + 0.25, 'duration': e.value.$2, 'label': 'voice'},
            ],
          },
        if (music)
          {
            'id': 'music',
            'kind': 'audio',
            'clips': [{'id': 'm', 'start': 0, 'duration': total, 'label': 'music'}],
          },
      ],
    };
  }
}
