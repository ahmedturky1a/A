import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../ui/widgets.dart';
import 'workspace.dart';

const projectTypes = [
  'new_video', 'edit_existing', 'images_to_video', 'text_to_video', 'advertisement',
  'motion_graphics', 'medical', 'educational', 'auto_edit', 'custom',
];

Future<void> openCreateProject(BuildContext context) =>
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => const CreateProjectScreen()));

class CreateProjectScreen extends StatefulWidget {
  const CreateProjectScreen({super.key});

  @override
  State<CreateProjectScreen> createState() => _CreateProjectScreenState();
}

class _CreateProjectScreenState extends State<CreateProjectScreen> {
  final _name = TextEditingController();
  String _type = 'new_video';
  String _mode = 'professional';
  bool _busy = false;

  Future<void> _create() async {
    if (_name.text.trim().isEmpty) return;
    final app = context.app;
    setState(() => _busy = true);
    try {
      final p = Map<String, dynamic>.from(await app.api.post('/projects', body: {
        'name': _name.text.trim(),
        'project_type': _type,
        'mode': _mode,
        'settings': {'language': app.lang},
      }));
      if (!mounted) return;
      Navigator.of(context).pushReplacement(MaterialPageRoute(builder: (_) => WorkspaceScreen(project: p)));
    } catch (e) {
      if (mounted) toast(context, errorText(context, e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('new_project'))),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        TextField(
          key: const Key('project_name'),
          controller: _name,
          decoration: InputDecoration(labelText: context.tr('project_name')),
        ),
        SectionTitle(context.tr('project_type')),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final t in projectTypes)
            ChoiceChip(
              label: Text(context.tr('type_$t')),
              selected: _type == t,
              onSelected: (_) => setState(() => _type = t),
            ),
        ]),
        SectionTitle(context.tr('mode')),
        SegmentedButton<String>(
          segments: [
            ButtonSegment(value: 'automatic', label: Text(context.tr('mode_automatic')), icon: const Icon(Icons.bolt)),
            ButtonSegment(value: 'professional', label: Text(context.tr('mode_professional')), icon: const Icon(Icons.tune)),
          ],
          selected: {_mode},
          onSelectionChanged: (s) => setState(() => _mode = s.first),
        ),
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(context.tr(_mode == 'automatic' ? 'mode_auto_hint' : 'mode_pro_hint'),
              style: Theme.of(context).textTheme.bodySmall),
        ),
        const SizedBox(height: 24),
        FilledButton(onPressed: _busy ? null : _create, child: Text(context.tr('create'))),
      ]),
    );
  }
}
