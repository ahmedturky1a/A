import 'dart:math';

/// The production settings with the same defaults the server uses, tuned for a phone (720p by default,
/// 4K made on the phone as 1080p).
Map<String, dynamic> defaultSettings(String lang) => {
      'duration_seconds': 30,
      'aspect_ratio': '9:16',
      'quality': '720p',
      'fps': 30,
      'language': lang,
      'style': 'cinematic',
      'tier': 'balanced',
      'voiceover': true,
      'subtitles': true,
      'music': true,
      'music_mood': 'calm',
      'platforms': ['instagram_reels', 'tiktok', 'whatsapp'],
    };

const _base = {'16:9': (1920, 1080), '9:16': (1080, 1920), '1:1': (1080, 1080), '4:5': (1080, 1350), '21:9': (2560, 1080)};
const _scale = {'720p': 2 / 3, '1080p': 1.0, '4k': 1.0};

(int, int) dimensions(Map s) {
  final b = _base[s['aspect_ratio']] ?? _base['16:9']!;
  final k = _scale[s['quality']] ?? 2 / 3;
  int even(double v) => (v / 2).round() * 2;
  return (even(b.$1 * k), even(b.$2 * k));
}

List<String> sentences(String text) => text
    .split(RegExp(r'(?<=[.!؟?\n])\s+|\n+'))
    .map((e) => e.trim())
    .where((e) => e.isNotEmpty)
    .toList();

/// The plan the phone writes by itself: one scene per picture or clip (or graphic cards when there are
/// none), narration taken from the request sentence by sentence, a title first and a call to action last.
Map<String, dynamic> rulePlan(Map project, Map s, List<Map> media) {
  final visuals = media.where((m) => m['kind'] == 'video' || m['kind'] == 'image').toList();
  final target = (s['duration_seconds'] as num? ?? 30).toDouble();
  var n = max(visuals.length, (target / 6).ceil());
  n = n.clamp(1, 40);
  final each = double.parse((target / n).toStringAsFixed(2));
  final request = '${project['request_text'] ?? ''}';
  final lines = sentences(request);
  final name = '${project['name'] ?? ''}';
  final scenes = <Map<String, dynamic>>[];
  for (var i = 0; i < n; i++) {
    final v = i < visuals.length ? visuals[i] : null;
    final src = v == null ? 'graphic' : (v['kind'] == 'video' ? 'upload' : 'image');
    var dur = each;
    if (src == 'upload' && v!['duration_seconds'] != null) {
      dur = min(dur, max(1.0, (v['duration_seconds'] as num).toDouble()));
    }
    final text = i < lines.length ? lines[i] : '';
    final style = i == 0 ? 'title' : (i == n - 1 && n > 1 ? 'cta' : (src == 'graphic' ? 'kinetic' : 'lower_third'));
    var onScreen = (src == 'graphic' || i == 0) ? _clip(text, 60) : '';
    if (src == 'graphic' && onScreen.isEmpty) onScreen = name;
    scenes.add({
      'purpose': i == 0 ? 'opening' : (i == n - 1 ? 'closing' : 'body'),
      'duration': dur,
      'visual_source': src,
      'asset_id': v?['id'],
      'src_in': 0.0,
      'narration': s['voiceover'] == false ? '' : text,
      'on_screen_text': onScreen,
      'text_style': onScreen.isEmpty ? 'none' : style,
      'camera': i.isEven ? 'zoom_in' : 'zoom_out',
      'transition': 'fade',
    });
  }
  return {
    'title': name,
    'objective': request.length > 200 ? request.substring(0, 200) : (request.isEmpty ? name : request),
    'audience': 'general',
    'tone': s['style'],
    'hook': lines.isNotEmpty ? lines.first : name,
    'cta': lines.length > 1 ? lines.last : '',
    'music_mood': s['music_mood'],
    'scenes': scenes,
    'notes': <String>[],
  };
}

String _clip(String t, int n) {
  var s = t.length > n ? t.substring(0, n) : t;
  s = s.replaceAll(RegExp(r'[ .۔]+$'), '');
  return s;
}

/// Colours for the graphic scenes, by style.
(String, String, String) palette(String style) => switch (style) {
      'medical' => ('#0B4F6C', '#01BAEF', '#20BF55'),
      'corporate' => ('#0F172A', '#1E3A8A', '#F59E0B'),
      'playful' => ('#7B2CBF', '#FF6D00', '#FFD60A'),
      'minimal' => ('#1F2937', '#4B5563', '#10B981'),
      'documentary' => ('#2B2118', '#6B4F3A', '#E9C46A'),
      'social' => ('#26184A', '#E97056', '#FFC478'),
      _ => ('#26184A', '#5B2A86', '#E97056'), // cinematic
    };

/// A soft background track made on the phone (no download, no licence): a slow chord pad whose notes
/// follow the mood, changing every four seconds.
String musicExpression(String mood) {
  const chords = {
    'calm': [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63]],
    'uplifting': [[261.63, 329.63, 392.0], [196.0, 246.94, 293.66]],
    'corporate': [[196.0, 246.94, 293.66], [220.0, 277.18, 329.63]],
    'dramatic': [[146.83, 174.61, 220.0], [138.59, 164.81, 207.65]],
    'energetic': [[293.66, 369.99, 440.0], [329.63, 415.3, 493.88]],
    'medical': [[261.63, 329.63, 392.0], [220.0, 261.63, 329.63]],
  };
  final c = chords[mood] ?? chords['calm']!;
  String chord(List<double> f) => f.map((x) => 'sin(2*PI*$x*t)').join('+');
  final speed = mood == 'energetic' ? 2.0 : 0.25;
  return '0.18*(if(lt(mod(t,8),4),${chord(c[0])},${chord(c[1])}))*(0.7+0.3*sin(2*PI*$speed*t))';
}
