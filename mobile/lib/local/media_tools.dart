import 'dart:convert';
import 'dart:io';

import 'package:ffmpeg_kit_flutter_new_min_gpl/ffmpeg_kit.dart';
import 'package:ffmpeg_kit_flutter_new_min_gpl/ffprobe_kit.dart';
import 'package:ffmpeg_kit_flutter_new_min_gpl/return_code.dart';

class MediaToolError implements Exception {
  MediaToolError(this.message, [this.log = '']);

  final String message;
  final String log;

  @override
  String toString() => 'MediaToolError: $message';
}

/// Facts about a media file, read with ffprobe.
class ProbeInfo {
  ProbeInfo({this.duration, this.width, this.height, this.hasVideo = false, this.hasAudio = false, this.fps});

  final double? duration;
  final int? width;
  final int? height;
  final bool hasVideo;
  final bool hasAudio;
  final double? fps;

  static ProbeInfo fromJson(Map j) {
    final streams = [for (final s in (j['streams'] as List? ?? [])) Map<String, dynamic>.from(s as Map)];
    final v = streams.where((s) => s['codec_type'] == 'video').firstOrNull;
    final a = streams.where((s) => s['codec_type'] == 'audio').firstOrNull;
    double? fps;
    final r = v?['avg_frame_rate'] as String?;
    if (r != null && r.contains('/')) {
      final p = r.split('/');
      final d = double.tryParse(p[1]) ?? 0;
      if (d > 0) fps = (double.tryParse(p[0]) ?? 0) / d;
    }
    final dur = double.tryParse('${(j['format'] as Map?)?['duration'] ?? v?['duration'] ?? a?['duration'] ?? ''}');
    return ProbeInfo(
      duration: dur,
      width: (v?['width'] as num?)?.toInt(),
      height: (v?['height'] as num?)?.toInt(),
      hasVideo: v != null,
      hasAudio: a != null,
      fps: fps,
    );
  }
}

/// Runs FFmpeg and FFprobe. On the phone this is FFmpegKit (the phone's own processor); in tests on a
/// computer it is the ffmpeg program installed there.
abstract class MediaTools {
  Future<void> ffmpeg(List<String> args);
  Future<Map> probeJson(String path);
  Future<void> cancel();

  Future<ProbeInfo> probe(String path) async => ProbeInfo.fromJson(await probeJson(path));
}

const _probeArgs = ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams'];

class DeviceMediaTools extends MediaTools {
  @override
  Future<void> ffmpeg(List<String> args) async {
    final s = await FFmpegKit.executeWithArguments(['-hide_banner', '-y', ...args]);
    final rc = await s.getReturnCode();
    if (ReturnCode.isSuccess(rc)) return;
    if (ReturnCode.isCancel(rc)) throw MediaToolError('cancelled');
    final log = (await s.getAllLogsAsString()) ?? '';
    throw MediaToolError('FFmpeg failed (${rc?.getValue()})', _tail(log));
  }

  @override
  Future<Map> probeJson(String path) async {
    final s = await FFprobeKit.executeWithArguments([..._probeArgs, path]);
    final out = await s.getOutput() ?? '';
    try {
      return jsonDecode(out) as Map;
    } catch (_) {
      throw MediaToolError('Could not read the file', _tail(out));
    }
  }

  @override
  Future<void> cancel() => FFmpegKit.cancel();
}

class ProcessMediaTools extends MediaTools {
  ProcessMediaTools({this.ffmpegPath = 'ffmpeg', this.ffprobePath = 'ffprobe'});

  final String ffmpegPath;
  final String ffprobePath;
  Process? _running;

  @override
  Future<void> ffmpeg(List<String> args) async {
    final p = await Process.start(ffmpegPath, ['-hide_banner', '-nostdin', '-y', ...args]);
    _running = p;
    final err = StringBuffer();
    final drains = [
      p.stdout.drain<void>(),
      p.stderr.transform(utf8.decoder).forEach(err.write),
    ];
    final code = await p.exitCode;
    await Future.wait(drains);
    _running = null;
    if (code != 0) throw MediaToolError('FFmpeg failed ($code)', _tail(err.toString()));
  }

  @override
  Future<Map> probeJson(String path) async {
    final r = await Process.run(ffprobePath, [..._probeArgs, path]);
    try {
      return jsonDecode(r.stdout as String) as Map;
    } catch (_) {
      throw MediaToolError('Could not read the file', _tail('${r.stderr}'));
    }
  }

  @override
  Future<void> cancel() async => _running?.kill();
}

String _tail(String s, [int n = 1500]) => s.length <= n ? s : s.substring(s.length - n);
