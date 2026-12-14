/// Bytes to upload, read part by part so a 20 GB video never has to fit in memory.
abstract class UploadSource {
  String get name;
  int get size;
  String get mime;
  Future<List<int>> read(int start, int end);
}

class BytesSource implements UploadSource {
  BytesSource(this.name, this.bytes, this.mime);

  @override
  final String name;
  final List<int> bytes;
  @override
  final String mime;

  @override
  int get size => bytes.length;

  @override
  Future<List<int>> read(int start, int end) async => bytes.sublist(start, end);
}

String mimeFor(String name) {
  final ext = name.split('.').last.toLowerCase();
  const m = {
    'mp4': 'video/mp4', 'mov': 'video/quicktime', 'mkv': 'video/x-matroska', 'webm': 'video/webm',
    'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp', 'svg': 'image/svg+xml',
    'mp3': 'audio/mpeg', 'wav': 'audio/wav', 'm4a': 'audio/mp4', 'aac': 'audio/aac', 'ogg': 'audio/ogg',
    'ttf': 'font/ttf', 'otf': 'font/otf', 'cube': 'application/octet-stream',
  };
  return m[ext] ?? 'application/octet-stream';
}

String kindFor(String name) {
  final mime = mimeFor(name);
  if (mime.startsWith('video/')) return 'video';
  if (mime.startsWith('image/')) return 'image';
  if (mime.startsWith('audio/')) return 'audio';
  if (mime.startsWith('font/')) return 'font';
  if (name.toLowerCase().endsWith('.cube')) return 'lut';
  return 'image';
}
