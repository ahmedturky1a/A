import 'package:cross_file/cross_file.dart';

import 'upload_source.dart';

/// A picked file (device path on Android, blob on the web), read part by part without loading it whole.
class XFileSource implements UploadSource {
  XFileSource(this.file, this.name, this.size);

  final XFile file;
  @override
  final String name;
  @override
  final int size;

  @override
  String get mime => mimeFor(name);

  @override
  Future<List<int>> read(int start, int end) async {
    final out = <int>[];
    await for (final chunk in file.openRead(start, end)) {
      out.addAll(chunk);
    }
    return out;
  }
}
