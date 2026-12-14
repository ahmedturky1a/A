import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/format.dart';
import '../ui/widgets.dart';
import 'rendering.dart';
import 'workspace.dart';
import 'player.dart';

List<Map<String, dynamic>> _maps(Object? l) =>
    List<Map<String, dynamic>>.from((l as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)));

/// One project: overview with the running job, script and scenes, storyboard, timeline, media,
/// versions with restore, quality report and deliverables.
class ProjectDetailScreen extends StatefulWidget {
  const ProjectDetailScreen({super.key, required this.projectId, this.watchJobId});

  final String projectId;
  final String? watchJobId;

  @override
  State<ProjectDetailScreen> createState() => _ProjectDetailScreenState();
}

class _ProjectData {
  _ProjectData(this.memory, this.jobs, this.versions, this.deliverables, this.media);

  final Map<String, dynamic> memory;
  final List<Map<String, dynamic>> jobs;
  final List<Map<String, dynamic>> versions;
  final List<Map<String, dynamic>> deliverables;
  final List<Map<String, dynamic>> media;

  Map<String, dynamic> get project => Map<String, dynamic>.from(memory['project']);

  Map<String, dynamic>? latest(String kind) {
    final v = (memory['latest'] as Map?)?[kind];
    return v == null ? null : Map<String, dynamic>.from(v['data'] as Map);
  }
}

class _ProjectDetailScreenState extends State<ProjectDetailScreen> {
  Future<_ProjectData> _load() async {
    final api = context.app.api;
    final id = widget.projectId;
    final r = await Future.wait([
      api.get('/projects/$id/memory'),
      api.get('/jobs', query: {'project_id': id, 'limit': 10}),
      api.get('/projects/$id/versions'),
      api.get('/projects/$id/deliverables'),
      api.get('/media', query: {'project_id': id, 'limit': 100}),
    ]);
    return _ProjectData(Map<String, dynamic>.from(r[0]), _maps(r[1]['items']), _maps(r[2]), _maps(r[3]),
        _maps(r[4]['items']).where((m) => m['kind'] != 'deliverable').toList());
  }

  @override
  Widget build(BuildContext context) {
    final tabs = ['overview', 'script', 'storyboard', 'timeline', 'media', 'versions', 'qa', 'deliverables'];
    return DefaultTabController(
      length: tabs.length,
      child: Scaffold(
        appBar: AppBar(
          title: Text(context.tr('open_project')),
          bottom: TabBar(isScrollable: true, tabs: [for (final t in tabs) Tab(text: context.tr(t))]),
        ),
        body: AsyncView<_ProjectData>(
          pollEvery: const Duration(seconds: 4),
          load: _load,
          builder: (context, d, reload) => TabBarView(children: [
            _Overview(d: d, reload: reload),
            _ScriptTab(d: d),
            _StoryboardTab(d: d),
            _TimelineTab(d: d),
            _MediaTab(items: d.media),
            _VersionsTab(d: d, reload: reload),
            _QaTab(d: d),
            _DeliverablesTab(items: d.deliverables),
          ]),
        ),
      ),
    );
  }
}

Widget _empty(BuildContext c) => ListView(children: [Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(c.tr('no_data'))))]);

class _Overview extends StatelessWidget {
  const _Overview({required this.d, required this.reload});

  final _ProjectData d;
  final Future<void> Function() reload;

  Future<void> _post(BuildContext context, String path, Object body) async {
    try {
      await context.app.api.post(path, body: body);
      if (context.mounted) toast(context, context.tr('revise_started'));
      await reload();
    } catch (e) {
      if (context.mounted) toast(context, errorText(context, e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = d.project;
    final s = Map<String, dynamic>.from(p['settings'] ?? {});
    final done = d.latest('render') != null;
    return ListView(padding: const EdgeInsets.all(12), children: [
      ListTile(
        title: Text(p['name'], style: Theme.of(context).textTheme.titleLarge),
        subtitle: Text('${context.tr('type_${p['project_type']}')} · ${context.tr('mode_${p['mode']}')}'),
        trailing: StatusChip(p['status'], prefix: 'project_status_'),
      ),
      if ((p['request_text'] ?? '').toString().isNotEmpty)
        Padding(padding: const EdgeInsets.symmetric(horizontal: 16), child: Text(p['request_text'])),
      Padding(
        padding: const EdgeInsets.all(16),
        child: Wrap(spacing: 6, runSpacing: 6, children: [
          for (final k in ['duration_seconds', 'aspect_ratio', 'quality', 'language', 'tier'])
            if (s[k] != null) Chip(label: Text('${context.tr(k == 'duration_seconds' ? 'duration' : k == 'aspect_ratio' ? 'aspect' : k)}: ${s[k]}')),
        ]),
      ),
      Wrap(spacing: 8, runSpacing: 8, children: [
        FilledButton.tonalIcon(
          icon: const Icon(Icons.edit_note),
          label: Text(context.tr('workspace')),
          onPressed: () => Navigator.of(context)
              .push(MaterialPageRoute(builder: (_) => WorkspaceScreen(project: p)))
              .then((_) => reload()),
        ),
        if (done) ...[
          OutlinedButton(
            onPressed: () async {
              final mood = await showDialog<String>(
                context: context,
                builder: (dc) => SimpleDialog(title: Text(context.tr('music')), children: [
                  for (final m in ['calm', 'uplifting', 'corporate', 'dramatic', 'energetic', 'medical'])
                    SimpleDialogOption(
                      onPressed: () => Navigator.pop(dc, m),
                      child: Text(m + (m == s['music_mood'] ? '  ✓' : '')),
                    ),
                ]),
              );
              if (mood != null && context.mounted) {
                await _post(context, '/projects/${p['id']}/revise',
                    {'from_stage': 'audio_processing', 'settings_patch': {'music_mood': mood}});
              }
            },
            child: Text(context.tr('change_music')),
          ),
          OutlinedButton(
            onPressed: () => _post(context, '/projects/${p['id']}/revise', {'from_stage': 'subtitles'}),
            child: Text(context.tr('change_subtitles')),
          ),
        ],
      ]),
      SectionTitle(context.tr('jobs')),
      if (d.jobs.isEmpty) Padding(padding: const EdgeInsets.all(8), child: Text(context.tr('no_jobs'))),
      for (final j in d.jobs.take(3)) JobCard(job: j, onChanged: reload, expanded: jobActive(j)),
    ]);
  }
}

class _ScriptTab extends StatelessWidget {
  const _ScriptTab({required this.d});

  final _ProjectData d;

  @override
  Widget build(BuildContext context) {
    final plan = d.latest('plan');
    final script = d.latest('script');
    if (plan == null && script == null) return _empty(context);
    return ListView(padding: const EdgeInsets.all(12), children: [
      if (plan != null) ...[
        Text(plan['title'] ?? '', style: Theme.of(context).textTheme.titleLarge),
        for (final k in ['objective', 'audience', 'tone', 'hook', 'cta'])
          if ((plan[k] ?? '').toString().isNotEmpty) ListTile(dense: true, title: Text(k), subtitle: Text('${plan[k]}')),
      ],
      SectionTitle(context.tr('script')),
      for (final (i, sc) in _maps((script ?? plan)?['scenes']).indexed)
        ListTile(
          leading: CircleAvatar(radius: 14, child: Text('${i + 1}')),
          title: Text('${sc['narration'] ?? ''}'),
          subtitle: Text('${sc['text'] ?? sc['on_screen_text'] ?? ''}'),
        ),
    ]);
  }
}

class _StoryboardTab extends StatelessWidget {
  const _StoryboardTab({required this.d});

  final _ProjectData d;

  @override
  Widget build(BuildContext context) {
    final scenes = _maps((d.latest('storyboard') ?? d.latest('plan'))?['scenes']);
    if (scenes.isEmpty) return _empty(context);
    return ListView(padding: const EdgeInsets.all(8), children: [
      for (final (i, s) in scenes.indexed)
        Card(
          child: ListTile(
            leading: CircleAvatar(child: Text('${i + 1}')),
            title: Text(s['purpose'] ?? ''),
            subtitle: Text([
              '${(s['duration'] as num?)?.toStringAsFixed(1)}s · ${s['visual_source']} · ${s['camera']} · ${s['transition']}',
              if ((s['on_screen_text'] ?? '').toString().isNotEmpty) '“${s['on_screen_text']}” (${s['text_style']})',
              if ((s['visual_prompt'] ?? '').toString().isNotEmpty) s['visual_prompt'],
            ].join('\n')),
            isThreeLine: true,
          ),
        ),
    ]);
  }
}

class _TimelineTab extends StatelessWidget {
  const _TimelineTab({required this.d});

  final _ProjectData d;

  @override
  Widget build(BuildContext context) {
    final tl = d.latest('timeline');
    if (tl == null) return _empty(context);
    final tracks = _maps(tl['tracks']);
    double end = 0;
    for (final t in tracks) {
      for (final c in _maps(t['clips'])) {
        final e = (c['start'] as num? ?? 0) + (c['duration'] as num? ?? 0);
        if (e > end) end = e.toDouble();
      }
    }
    return ListView(padding: const EdgeInsets.all(12), children: [
      Text('${tl['width']}×${tl['height']} · ${tl['fps']} fps · ${duration(end)}'),
      const SizedBox(height: 12),
      for (final t in tracks) ...[
        Text('${t['kind']} (${_maps(t['clips']).length})', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 4),
        LayoutBuilder(builder: (context, box) {
          final w = box.maxWidth;
          return SizedBox(
            height: 28,
            child: Stack(children: [
              for (final c in _maps(t['clips']))
                PositionedDirectional(
                  start: end == 0 ? 0 : w * (c['start'] as num) / end,
                  width: end == 0 ? w : (w * (c['duration'] as num) / end).clamp(2, w),
                  top: 0,
                  bottom: 0,
                  child: Tooltip(
                    message: '${c['label'] ?? c['text'] ?? c['type'] ?? ''}',
                    child: Container(
                      margin: const EdgeInsets.symmetric(horizontal: 1),
                      decoration: BoxDecoration(
                        color: Theme.of(context).colorScheme.primaryContainer,
                        borderRadius: BorderRadius.circular(4),
                      ),
                    ),
                  ),
                ),
            ]),
          );
        }),
        const SizedBox(height: 12),
      ],
    ]);
  }
}

class _MediaTab extends StatelessWidget {
  const _MediaTab({required this.items});

  final List<Map<String, dynamic>> items;

  @override
  Widget build(BuildContext context) {
    if (items.isEmpty) return _empty(context);
    return ListView(children: [
      for (final m in items)
        ListTile(
          leading: Icon(m['kind'] == 'video' ? Icons.movie_outlined : m['kind'] == 'image' ? Icons.image_outlined : Icons.insert_drive_file_outlined),
          title: Text(m['filename']),
          subtitle: Text('${m['kind']} · ${bytes(m['size_bytes'] as num)}'
              '${m['duration_seconds'] != null ? ' · ${duration(m['duration_seconds'] as num)}' : ''}'),
        ),
    ]);
  }
}

class _VersionsTab extends StatelessWidget {
  const _VersionsTab({required this.d, required this.reload});

  final _ProjectData d;
  final Future<void> Function() reload;

  @override
  Widget build(BuildContext context) {
    if (d.versions.isEmpty) return _empty(context);
    return ListView(children: [
      for (final v in d.versions)
        ListTile(
          title: Text('${v['kind']} v${v['version_no']}'),
          subtitle: Text([(v['note'] ?? ''), '${v['created_at']}'.split('.').first.replaceFirst('T', ' ')]
              .where((e) => e.toString().isNotEmpty)
              .join(' · ')),
          trailing: TextButton(
            onPressed: () async {
              try {
                await context.app.api.post('/projects/${d.project['id']}/versions/${v['id']}/restore');
                if (context.mounted) toast(context, context.tr('restored', {'n': v['version_no']}));
                await reload();
              } catch (e) {
                if (context.mounted) toast(context, errorText(context, e));
              }
            },
            child: Text(context.tr('restore')),
          ),
        ),
    ]);
  }
}

class _QaTab extends StatelessWidget {
  const _QaTab({required this.d});

  final _ProjectData d;

  @override
  Widget build(BuildContext context) {
    final r = d.latest('quality_report');
    if (r == null) return _empty(context);
    final passed = r['passed'] == true;
    final cs = Theme.of(context).colorScheme;
    return ListView(children: [
      ListTile(
        leading: Icon(passed ? Icons.verified : Icons.report, color: passed ? Colors.green : cs.error),
        title: Text(context.tr(passed ? 'passed' : 'failed')),
        subtitle: (r['fixes'] as List? ?? []).isEmpty ? null : Text('fixes: ${(r['fixes'] as List).join(', ')}'),
      ),
      for (final c in _maps(r['checks']))
        ListTile(
          dense: true,
          leading: Icon(switch (c['status']) {
            'pass' => Icons.check,
            'warn' => Icons.warning_amber,
            'fail' => Icons.close,
            _ => Icons.remove,
          }, color: c['status'] == 'fail' ? cs.error : c['status'] == 'warn' ? Colors.orange : null),
          title: Text('${c['name']}'),
          subtitle: Text([c['category'], if (c['value'] != null) '${c['value']}', if ((c['note'] ?? '') != '') c['note']].join(' · ')),
        ),
    ]);
  }
}

class _DeliverablesTab extends StatelessWidget {
  const _DeliverablesTab({required this.items});

  final List<Map<String, dynamic>> items;

  @override
  Widget build(BuildContext context) {
    if (items.isEmpty) return _empty(context);
    return ListView(children: [
      for (final m in items)
        ListTile(
          leading: const Icon(Icons.movie_creation),
          title: Text(m['filename']),
          subtitle: Text([
            if ((m['meta'] as Map?)?['preset'] != null) (m['meta'] as Map)['preset'],
            if (m['width'] != null) '${m['width']}×${m['height']}',
            if (m['duration_seconds'] != null) duration(m['duration_seconds'] as num),
            bytes(m['size_bytes'] as num),
          ].join(' · ')),
          onTap: context.app.isLocal ? () => openPlayer(context, m) : null,
          trailing: context.app.isLocal
              ? LocalVideoActions(item: m)
              : IconButton(
                  tooltip: context.tr('download'),
                  icon: const Icon(Icons.link),
                  onPressed: () async {
                    try {
                      final r = await context.app.api.get('/media/${m['id']}/download-url');
                      await Clipboard.setData(ClipboardData(text: r['url'] as String));
                      if (context.mounted) toast(context, context.tr('link_copied'));
                    } catch (e) {
                      if (context.mounted) toast(context, errorText(context, e));
                    }
                  },
                ),
        ),
    ]);
  }
}
