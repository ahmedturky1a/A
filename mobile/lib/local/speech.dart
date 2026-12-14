import 'dart:io';

import 'package:flutter_tts/flutter_tts.dart';

/// Turns narration into a sound file with the phone's own text-to-speech engine (works offline when the
/// language's voice is installed on the phone).
abstract class Speech {
  /// Writes [text] spoken in [lang] to [path] (a .wav file). Returns false when the phone has no voice
  /// for that language.
  Future<bool> toFile(String text, String lang, String path);
}

class DeviceSpeech implements Speech {
  FlutterTts? _tts;

  static const _locales = {
    'ar': ['ar', 'ar-SA', 'ar-EG', 'ar-AE'],
    'en': ['en-US', 'en-GB', 'en'],
    'fr': ['fr-FR', 'fr'],
    'tr': ['tr-TR', 'tr'],
    'ku': ['ku', 'ckb', 'ckb-IQ', 'ku-TR'],
  };

  @override
  Future<bool> toFile(String text, String lang, String path) =>
      // a phone without a working speech engine must not hold the video up
      _toFile(text, lang, path).timeout(const Duration(seconds: 45), onTimeout: () => false).catchError((_) => false);

  Future<bool> _toFile(String text, String lang, String path) async {
    final tts = _tts ??= FlutterTts();
    await tts.awaitSynthCompletion(true);
    var ok = false;
    for (final l in _locales[lang] ?? [lang]) {
      try {
        if (await tts.isLanguageAvailable(l) == true) {
          final r = await tts.setLanguage(l);
          if (r == 1 || r == true) {
            ok = true;
            break;
          }
        }
      } catch (_) {}
    }
    if (!ok) return false;
    await tts.setSpeechRate(0.48);
    final f = File(path);
    if (f.existsSync()) f.deleteSync();
    final r = await tts.synthesizeToFile(text, path, true);
    if (!(r == 1 || r == true)) return false;
    // some engines report completion a moment before the file is closed
    for (var i = 0; i < 20 && (!f.existsSync() || f.lengthSync() < 100); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 150));
    }
    return f.existsSync() && f.lengthSync() >= 100;
  }
}

/// For tests on a computer: a short tone in place of a voice, made with ffmpeg.
class ToneSpeech implements Speech {
  ToneSpeech(this.run);

  final Future<void> Function(List<String> args) run;

  @override
  Future<bool> toFile(String text, String lang, String path) async {
    final secs = (text.length / 14).clamp(1.0, 12.0);
    await run(['-f', 'lavfi', '-i', 'sine=frequency=440:duration=${secs.toStringAsFixed(2)}', '-ac', '1', path]);
    return true;
  }
}
