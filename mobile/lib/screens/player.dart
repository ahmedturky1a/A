import 'dart:io';

import 'package:gal/gal.dart';
import 'package:material_ui/material_ui.dart';
import 'package:share_plus/share_plus.dart';
import 'package:video_player/video_player.dart';

import '../core/app_state.dart';
import '../ui/widgets.dart';

/// Play, save to the gallery or share a finished video that lives on the phone.
class LocalVideoActions extends StatelessWidget {
  const LocalVideoActions({super.key, required this.item});

  final Map<String, dynamic> item;

  @override
  Widget build(BuildContext context) {
    return Row(mainAxisSize: MainAxisSize.min, children: [
      IconButton(
        key: Key('play_${item['id']}'),
        tooltip: context.tr('play'),
        icon: const Icon(Icons.play_circle_outline),
        onPressed: () => openPlayer(context, item),
      ),
      PopupMenuButton<String>(
        key: Key('more_${item['id']}'),
        onSelected: (v) => v == 'save' ? saveToGallery(context, item) : shareVideo(context, item),
        itemBuilder: (_) => [
          PopupMenuItem(value: 'save', child: Text(context.tr('save_to_gallery'))),
          PopupMenuItem(value: 'share', child: Text(context.tr('share'))),
        ],
      ),
    ]);
  }
}

File? _file(BuildContext context, Map item) {
  final f = File('${item['path']}');
  if (f.existsSync()) return f;
  toast(context, context.tr('file_missing'));
  return null;
}

Future<void> openPlayer(BuildContext context, Map item) async {
  final f = _file(context, item);
  if (f == null) return;
  await Navigator.of(context).push(MaterialPageRoute(builder: (_) => PlayerScreen(file: f, title: '${item['filename']}')));
}

Future<void> saveToGallery(BuildContext context, Map item) async {
  final f = _file(context, item);
  if (f == null) return;
  try {
    if (!await Gal.hasPermission(toAlbum: true)) await Gal.requestPermission(toAlbum: true);
    await Gal.putVideo(f.path, album: 'Creative Studio');
    if (context.mounted) toast(context, context.tr('saved_to_gallery'));
  } catch (e) {
    if (context.mounted) toast(context, '$e');
  }
}

Future<void> shareVideo(BuildContext context, Map item) async {
  final f = _file(context, item);
  if (f == null) return;
  await SharePlus.instance.share(ShareParams(files: [XFile(f.path, mimeType: 'video/mp4')]));
}

class PlayerScreen extends StatefulWidget {
  const PlayerScreen({super.key, required this.file, required this.title});

  final File file;
  final String title;

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> {
  late final VideoPlayerController _c = VideoPlayerController.file(widget.file);
  String? _error;

  @override
  void initState() {
    super.initState();
    _c.initialize().then((_) {
      if (mounted) setState(() {});
      _c.play();
    }).catchError((Object e) {
      if (mounted) setState(() => _error = '$e');
    });
    _c.addListener(() {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ready = _c.value.isInitialized;
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(title: Text(widget.title, overflow: TextOverflow.ellipsis)),
      body: Center(
        child: _error != null
            ? Text(_error!, style: const TextStyle(color: Colors.white))
            : !ready
                ? const CircularProgressIndicator()
                : AspectRatio(aspectRatio: _c.value.aspectRatio, child: VideoPlayer(_c)),
      ),
      bottomNavigationBar: ready
          ? SafeArea(
              child: Row(children: [
                IconButton(
                  color: Colors.white,
                  icon: Icon(_c.value.isPlaying ? Icons.pause : Icons.play_arrow),
                  onPressed: () => _c.value.isPlaying ? _c.pause() : _c.play(),
                ),
                Expanded(child: VideoProgressIndicator(_c, allowScrubbing: true)),
                const SizedBox(width: 12),
              ]),
            )
          : null,
    );
  }
}
