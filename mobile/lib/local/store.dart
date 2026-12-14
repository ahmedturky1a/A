import 'dart:convert';
import 'dart:io';
import 'dart:math';

/// Everything the app keeps on the phone: projects, media, jobs and versions, in one JSON file inside the
/// app's own folder. Writes go to a temporary file first and then replace the old one, so a crash in the
/// middle of a save never leaves a half-written file.
class LocalStore {
  LocalStore(this.root);

  final Directory root;
  final Map<String, List<Map<String, dynamic>>> _data = {};
  bool _loaded = false;
  Future<void>? _saving;
  bool _dirty = false;

  File get _file => File('${root.path}/studio.json');

  Directory dir(String name) {
    final d = Directory('${root.path}/$name');
    if (!d.existsSync()) d.createSync(recursive: true);
    return d;
  }

  Future<void> load() async {
    if (_loaded) return;
    if (!root.existsSync()) root.createSync(recursive: true);
    if (_file.existsSync()) {
      try {
        final j = jsonDecode(await _file.readAsString()) as Map;
        j.forEach((k, v) => _data['$k'] = [for (final e in v as List) Map<String, dynamic>.from(e as Map)]);
      } catch (_) {
        // a damaged file: keep a copy for inspection and start clean rather than refusing to open
        await _file.copy('${_file.path}.damaged');
      }
    }
    _loaded = true;
  }

  List<Map<String, dynamic>> table(String name) => _data.putIfAbsent(name, () => []);

  Map<String, dynamic>? find(String name, String id) {
    for (final r in table(name)) {
      if (r['id'] == id) return r;
    }
    return null;
  }

  Map<String, dynamic> insert(String name, Map<String, dynamic> row) {
    row['id'] ??= newId();
    row['created_at'] ??= now();
    table(name).add(row);
    save();
    return row;
  }

  void remove(String name, String id) {
    table(name).removeWhere((r) => r['id'] == id);
    save();
  }

  /// Saves soon; several changes in a row become one write.
  Future<void> save() {
    _dirty = true;
    return _saving ??= Future<void>(() async {
      try {
        while (_dirty) {
          _dirty = false;
          final tmp = File('${_file.path}.tmp');
          await tmp.writeAsString(jsonEncode(_data), flush: true);
          await tmp.rename(_file.path);
        }
      } finally {
        _saving = null;
      }
    });
  }

  Future<void> flush() async {
    while (_saving != null) {
      await _saving;
    }
  }

  static String now() => DateTime.now().toUtc().toIso8601String();

  static String newId() {
    final r = Random.secure();
    return List.generate(12, (_) => r.nextInt(256).toRadixString(16).padLeft(2, '0')).join();
  }
}
