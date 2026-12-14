import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/format.dart';
import '../core/upload_source.dart';
import '../ui/pick.dart';
import '../ui/widgets.dart';

class MediaLibraryScreen extends StatefulWidget {
  const MediaLibraryScreen({super.key});

  @override
  State<MediaLibraryScreen> createState() => _MediaLibraryScreenState();
}

class _MediaLibraryScreenState extends State<MediaLibraryScreen> {
  String? _kind;
  int _gen = 0;
  final _uploads = <String, double>{};

  Future<void> _upload() async {
    final picked = await pickUploadSources();
    if (!mounted) return;
    final app = context.app;
    for (final src in picked) {
      setState(() => _uploads[src.name] = 0);
      try {
        await app.uploader.upload(src, kind: kindFor(src.name), onProgress: (f, _) {
          if (mounted) setState(() => _uploads[src.name] = f);
        });
        if (mounted) toast(context, '${context.tr('uploaded')}: ${src.name}');
      } catch (e) {
        if (mounted) toast(context, errorText(context, e));
      } finally {
        if (mounted) setState(() => _uploads.remove(src.name));
      }
    }
    if (mounted) setState(() => _gen++);
  }

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    const kinds = ['video', 'image', 'logo', 'audio', 'music', 'font'];
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('nav_media'))),
      floatingActionButton: FloatingActionButton(
        heroTag: 'fab_media',
        tooltip: context.tr('upload_media'),
        onPressed: _upload,
        child: const Icon(Icons.upload),
      ),
      body: Column(children: [
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.all(8),
          child: Row(children: [
            for (final k in [null, ...kinds])
              Padding(
                padding: const EdgeInsetsDirectional.only(end: 6),
                child: ChoiceChip(
                  label: Text(context.tr(k == null ? 'all' : 'kind_$k')),
                  selected: _kind == k,
                  onSelected: (_) => setState(() {
                    _kind = k;
                    _gen++;
                  }),
                ),
              ),
          ]),
        ),
        for (final e in _uploads.entries)
          ListTile(dense: true, title: Text(e.key), subtitle: LinearProgressIndicator(value: e.value == 0 ? null : e.value)),
        Expanded(
          child: AsyncView<List>(
            key: ValueKey('$_kind/$_gen'),
            load: () async => (await api.get('/media', query: {'kind': _kind, 'limit': 100}))['items'] as List,
            builder: (context, items, reload) => items.isEmpty
                ? ListView(children: [Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(context.tr('no_media'))))])
                : ListView.builder(
                    itemCount: items.length,
                    itemBuilder: (context, i) {
                      final m = Map<String, dynamic>.from(items[i]);
                      return Dismissible(
                        key: ValueKey(m['id']),
                        direction: DismissDirection.endToStart,
                        background: Container(color: Theme.of(context).colorScheme.errorContainer),
                        confirmDismiss: (_) async {
                          try {
                            await api.delete('/media/${m['id']}');
                            if (context.mounted) toast(context, context.tr('deleted'));
                            return true;
                          } catch (e) {
                            if (context.mounted) toast(context, errorText(context, e));
                            return false;
                          }
                        },
                        child: ListTile(
                          leading: Icon(switch (m['kind']) {
                            'video' || 'deliverable' => Icons.movie_outlined,
                            'image' || 'logo' => Icons.image_outlined,
                            'audio' || 'music' => Icons.audiotrack,
                            _ => Icons.insert_drive_file_outlined,
                          }),
                          title: Text(m['filename']),
                          subtitle: Text([
                            m['kind'],
                            bytes(m['size_bytes'] as num),
                            if (m['width'] != null) '${m['width']}×${m['height']}',
                            if (m['duration_seconds'] != null) duration(m['duration_seconds'] as num),
                          ].join(' · ')),
                        ),
                      );
                    },
                  ),
          ),
        ),
      ]),
    );
  }
}
