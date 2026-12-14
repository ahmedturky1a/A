import 'package:file_picker/file_picker.dart';

import '../core/upload_source.dart';
import '../core/xfile_source.dart';

/// Opens the system picker and returns the chosen files as upload sources.
Future<List<UploadSource>> pickUploadSources() async {
  final files = await FilePicker.pickFiles(type: FileType.any);
  final out = <UploadSource>[];
  for (final f in files) {
    final size = f.lengthSync() ?? await f.length() ?? 0;
    if (size > 0) out.add(XFileSource(f.xFile, f.name, size));
  }
  return out;
}
