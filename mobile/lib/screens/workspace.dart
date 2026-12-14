import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_state.dart';
import '../core/upload_source.dart';
import '../ui/pick.dart';
import '../ui/widgets.dart';
import 'project_detail.dart';

const _platforms = ['youtube', 'instagram_reels', 'tiktok', 'whatsapp', 'facebook', 'linkedin', 'x'];

/// The creative workspace: describe the video, attach files, set the production options, preview the
/// plan with its cost, then approve and produce.
class WorkspaceScreen extends StatefulWidget {
  const WorkspaceScreen({super.key, required this.project});

  final Map<String, dynamic> project;

  @override
  State<WorkspaceScreen> createState() => _WorkspaceScreenState();
}

class _Attachment {
  _Attachment(this.source);

  final UploadSource source;
  double progress = 0;
  String stage = '';
  String? assetId;
  String? error;
}

class _WorkspaceScreenState extends State<WorkspaceScreen> {
  late final Map<String, dynamic> _p = widget.project;
  late final _request = TextEditingController(text: _p['request_text'] ?? '');
  late Map<String, dynamic> _s = Map<String, dynamic>.from(_p['settings'] ?? {});
  final _attachments = <_Attachment>[];
  Map<String, dynamic>? _plan;
  bool _busy = false;

  String get _id => _p['id'];

  T _get<T>(String k, T fallback) => (_s[k] as T?) ?? fallback;

  void _set(String k, Object? v) => setState(() {
        _s = {..._s, k: v};
        _plan = null;
      });

  Future<void> _attach() async {
    final picked = await pickUploadSources();
    if (!mounted) return;
    final uploader = context.app.uploader;
    for (final src in picked) {
      final a = _Attachment(src);
      setState(() => _attachments.add(a));
      uploader
          .upload(src, kind: kindFor(src.name), projectId: _id, onProgress: (f, stage) {
            if (mounted) {
              setState(() {
                a.progress = f;
                a.stage = stage;
              });
            }
          })
          .then((m) => setState(() => a.assetId = m['id']))
          .catchError((Object e) {
            if (mounted) setState(() => a.error = errorText(context, e));
          });
    }
    setState(() => _plan = null);
  }

  bool get _uploading => _attachments.any((a) => a.assetId == null && a.error == null);

  Future<void> _saveProject() async {
    await context.app.api.patch('/projects/$_id', body: {'request_text': _request.text, 'settings': _s});
  }

  Future<void> _run(Future<void> Function() f) async {
    setState(() => _busy = true);
    try {
      await f();
    } catch (e) {
      if (mounted) toast(context, errorText(context, e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _preview() => _run(() async {
        await _saveProject();
        if (!mounted) return;
        final plan = await context.app.api.post('/projects/$_id/plan', body: {'instructions': ''});
        setState(() => _plan = Map<String, dynamic>.from(plan));
      });

  Future<void> _produce({required bool approve}) => _run(() async {
        final api = context.app.api;
        if (approve) {
          await api.post('/projects/$_id/plan/approve');
        } else {
          await _saveProject();
        }
        final job = await api.post('/projects/$_id/produce',
            body: {'use_approved_plan': approve}, idempotencyKey: newIdempotencyKey());
        if (!mounted) return;
        toast(context, context.tr('job_started'));
        Navigator.of(context).pushReplacement(MaterialPageRoute(
            builder: (_) => ProjectDetailScreen(projectId: _id, watchJobId: job['id'] as String?)));
      });

  Widget _dropdown<T>(String label, String key, T value, List<T> options, String Function(T) text) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: DropdownButtonFormField<T>(
          initialValue: options.contains(value) ? value : options.first,
          decoration: InputDecoration(labelText: context.tr(label)),
          items: [for (final o in options) DropdownMenuItem(value: o, child: Text(text(o)))],
          onChanged: (v) => _set(key, v),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final auto = _p['mode'] == 'automatic';
    final duration = _get<num>('duration_seconds', 30).toDouble();
    final platforms = List<String>.from(_get<List>('platforms', ['youtube']));
    return Scaffold(
      appBar: AppBar(title: Text(_p['name'] ?? context.tr('workspace'))),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Text(context.tr('describe'), style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        TextField(
          key: const Key('request'),
          controller: _request,
          minLines: 3,
          maxLines: 8,
          onChanged: (_) => _plan = null,
          decoration: InputDecoration(border: const OutlineInputBorder(), hintText: context.tr('describe_hint')),
        ),
        const SizedBox(height: 8),
        OutlinedButton.icon(onPressed: _attach, icon: const Icon(Icons.attach_file), label: Text(context.tr('attach'))),
        for (final a in _attachments)
          ListTile(
            dense: true,
            leading: Icon(a.error != null
                ? Icons.error_outline
                : a.assetId != null
                    ? Icons.check_circle
                    : Icons.cloud_upload_outlined),
            title: Text(a.source.name),
            subtitle: a.error != null
                ? Text(a.error!, style: TextStyle(color: Theme.of(context).colorScheme.error))
                : a.assetId != null
                    ? Text(context.tr('uploaded'))
                    : LinearProgressIndicator(value: a.stage == 'checksum' ? null : a.progress),
          ),
        SectionTitle(context.tr('nav_settings')),
        Text('${context.tr('duration')}: ${context.tr('seconds', {'n': duration.round()})}'),
        Slider(value: duration.clamp(5, 600), min: 5, max: 600, divisions: 119,
            onChanged: (v) => _set('duration_seconds', v.roundToDouble())),
        _dropdown<String>('aspect', 'aspect_ratio', _get('aspect_ratio', '16:9'),
            ['16:9', '9:16', '1:1', '4:5', '21:9'], (v) => v),
        _dropdown<String>('quality', 'quality', _get('quality', '1080p'), ['720p', '1080p', '4k'], (v) => v),
        _dropdown<int>('FPS', 'fps', _get<num>('fps', 30).toInt(), [24, 25, 30, 50, 60], (v) => '$v fps'),
        _dropdown<String>('language', 'language', _get('language', 'ar'), ['ar', 'en', 'fr', 'tr', 'ku'], (v) => v),
        _dropdown<String>('style', 'style', _get('style', 'cinematic'),
            ['cinematic', 'corporate', 'social', 'minimal', 'medical', 'documentary', 'playful'], (v) => v),
        _dropdown<String>('tier', 'tier', _get('tier', 'balanced'), ['economy', 'balanced', 'premium'],
            (v) => context.tr('tier_$v')),
        TextFormField(
          initialValue: _s['budget_credits']?.toString() ?? '',
          keyboardType: TextInputType.number,
          decoration: InputDecoration(labelText: context.tr('budget')),
          onChanged: (v) => _set('budget_credits', int.tryParse(v)),
        ),
        SwitchListTile(title: Text(context.tr('voiceover')), value: _get('voiceover', true),
            onChanged: (v) => _set('voiceover', v)),
        SwitchListTile(title: Text(context.tr('subtitles')), value: _get('subtitles', true),
            onChanged: (v) => _set('subtitles', v)),
        SwitchListTile(title: Text(context.tr('music')), value: _get('music', true), onChanged: (v) => _set('music', v)),
        SectionTitle(context.tr('platforms')),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final pf in _platforms)
            FilterChip(
              label: Text(pf),
              selected: platforms.contains(pf),
              onSelected: (on) {
                final next = [...platforms]..remove(pf);
                if (on) next.add(pf);
                if (next.isNotEmpty) _set('platforms', next);
              },
            ),
        ]),
        const SizedBox(height: 20),
        if (!auto || _plan != null)
          FilledButton.tonal(
            key: const Key('preview_plan'),
            onPressed: _busy || _uploading ? null : _preview,
            child: Text(context.tr('preview_plan')),
          ),
        if (_plan != null) _PlanView(plan: _plan!),
        const SizedBox(height: 12),
        if (auto && _plan == null)
          FilledButton(
            onPressed: _busy || _uploading ? null : () => _produce(approve: false),
            child: Text(context.tr('produce_now')),
          )
        else
          FilledButton(
            key: const Key('approve'),
            onPressed: _busy || _uploading || _plan == null ? null : () => _produce(approve: true),
            child: Text(context.tr(_plan == null ? 'plan_needed' : 'approve_produce')),
          ),
        if (_busy) const Padding(padding: EdgeInsets.all(12), child: LinearProgressIndicator()),
        const SizedBox(height: 40),
      ]),
    );
  }
}

class _PlanView extends StatelessWidget {
  const _PlanView({required this.plan});

  final Map<String, dynamic> plan;

  @override
  Widget build(BuildContext context) {
    final p = Map<String, dynamic>.from(plan['plan']);
    final est = Map<String, dynamic>.from(plan['estimate'] ?? {});
    final scenes = List<Map<String, dynamic>>.from((p['scenes'] as List).map((e) => Map<String, dynamic>.from(e)));
    final agents = List<Map<String, dynamic>>.from((plan['agents'] as List? ?? []).map((e) => Map<String, dynamic>.from(e)));
    final source = plan['source'] as String? ?? 'rules';
    return Card(
      margin: const EdgeInsets.only(top: 12),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(p['title'] ?? context.tr('plan'), style: Theme.of(context).textTheme.titleMedium),
          Text(source == 'rules' ? context.tr('plan_source_rules') : context.tr('plan_source_ai', {'p': source}),
              style: Theme.of(context).textTheme.bodySmall),
          const SizedBox(height: 8),
          Text('${context.tr('estimate')}: ${context.tr('credits_n', {'n': est['credits'] ?? '-'})}'
              '${est['cost_usd'] != null ? '  (\$${est['cost_usd']})' : ''}'),
          if ((p['hook'] ?? '').toString().isNotEmpty) Text('Hook: ${p['hook']}'),
          const Divider(),
          Text(context.tr('scenes'), style: Theme.of(context).textTheme.titleSmall),
          for (var i = 0; i < scenes.length; i++)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: CircleAvatar(radius: 14, child: Text('${i + 1}')),
              title: Text([scenes[i]['on_screen_text'], scenes[i]['purpose']]
                  .where((e) => (e ?? '').toString().isNotEmpty)
                  .join(' · ')),
              subtitle: Text('${(scenes[i]['duration'] as num).toStringAsFixed(1)}s · ${scenes[i]['visual_source']}'
                  '${(scenes[i]['narration'] ?? '').toString().isNotEmpty ? '\n${scenes[i]['narration']}' : ''}'),
            ),
          if (agents.isNotEmpty) ...[
            const Divider(),
            Text(context.tr('agents'), style: Theme.of(context).textTheme.titleSmall),
            Wrap(spacing: 6, runSpacing: 6, children: [
              for (final a in agents) Chip(label: Text(a['name'] ?? a['id']), visualDensity: VisualDensity.compact),
            ]),
          ],
          if ((p['notes'] as List? ?? []).isNotEmpty) ...[
            const Divider(),
            for (final n in p['notes'] as List) Text('• $n'),
          ],
        ]),
      ),
    );
  }
}
