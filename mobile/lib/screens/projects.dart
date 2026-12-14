import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../ui/widgets.dart';
import 'create_project.dart';
import 'project_detail.dart';

class ProjectsScreen extends StatelessWidget {
  const ProjectsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('nav_projects'))),
      floatingActionButton: FloatingActionButton(
        heroTag: 'fab_projects',
        tooltip: context.tr('new_project'),
        onPressed: () => openCreateProject(context),
        child: const Icon(Icons.add),
      ),
      body: AsyncView<List<Map<String, dynamic>>>(
        pollEvery: const Duration(seconds: 20),
        load: () async {
          final page = await api.get('/projects', query: {'limit': 100});
          return List<Map<String, dynamic>>.from((page['items'] as List).map((e) => Map<String, dynamic>.from(e)));
        },
        builder: (context, items, reload) => items.isEmpty
            ? ListView(children: [Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(context.tr('no_projects'))))])
            : ListView.separated(
                itemCount: items.length,
                separatorBuilder: (_, _) => const Divider(height: 1),
                itemBuilder: (context, i) {
                  final p = items[i];
                  final s = Map<String, dynamic>.from(p['settings'] ?? {});
                  return ListTile(
                    title: Text(p['name']),
                    subtitle: Text('${context.tr('type_${p['project_type']}')} · ${s['aspect_ratio'] ?? ''} · '
                        '${context.tr('seconds', {'n': (s['duration_seconds'] as num?)?.round() ?? ''})}'),
                    trailing: StatusChip(p['status'], prefix: 'project_status_'),
                    onTap: () => Navigator.of(context)
                        .push(MaterialPageRoute(builder: (_) => ProjectDetailScreen(projectId: p['id'])))
                        .then((_) => reload()),
                  );
                },
              ),
      ),
    );
  }
}
