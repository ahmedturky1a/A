import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/format.dart';
import '../ui/widgets.dart';
import 'create_project.dart';
import 'media_library.dart';
import 'project_detail.dart';
import 'projects.dart';
import 'rendering.dart';
import 'settings.dart';

class HomeShell extends StatefulWidget {
  const HomeShell({super.key});

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _tab = 0;

  void go(int tab) => setState(() => _tab = tab);

  @override
  Widget build(BuildContext context) {
    final pages = [
      DashboardScreen(onGo: go),
      const ProjectsScreen(),
      const MediaLibraryScreen(),
      const RenderingCenterScreen(),
      const SettingsScreen(),
    ];
    return Scaffold(
      body: IndexedStack(index: _tab, children: pages),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: go,
        destinations: [
          NavigationDestination(icon: const Icon(Icons.space_dashboard_outlined), label: context.tr('nav_home')),
          NavigationDestination(icon: const Icon(Icons.folder_outlined), label: context.tr('nav_projects')),
          NavigationDestination(icon: const Icon(Icons.perm_media_outlined), label: context.tr('nav_media')),
          NavigationDestination(icon: const Icon(Icons.movie_creation_outlined), label: context.tr('nav_render')),
          NavigationDestination(icon: const Icon(Icons.settings_outlined), label: context.tr('nav_settings')),
        ],
      ),
    );
  }
}

class DashboardScreen extends StatelessWidget {
  const DashboardScreen({super.key, required this.onGo});

  final void Function(int tab) onGo;

  @override
  Widget build(BuildContext context) {
    final app = context.app;
    final name = (app.me?['full_name'] as String?)?.trim();
    return Scaffold(
      appBar: AppBar(title: Text(name == null || name.isEmpty ? context.tr('dashboard') : name)),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => openCreateProject(context),
        icon: const Icon(Icons.add),
        label: Text(context.tr('new_project')),
      ),
      body: AsyncView<Map<String, dynamic>>(
        pollEvery: const Duration(seconds: 15),
        load: () async => Map<String, dynamic>.from(await app.api.get('/analytics/dashboard')),
        builder: (context, d, reload) {
          final credits = Map<String, dynamic>.from(d['credits']);
          final projects = Map<String, dynamic>.from(d['projects']);
          final recent = List<Map<String, dynamic>>.from(
              (d['recent_projects'] as List).map((e) => Map<String, dynamic>.from(e)));
          return ListView(padding: const EdgeInsets.only(bottom: 96), children: [
            GridView.count(
              crossAxisCount: 2,
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              padding: const EdgeInsets.all(12),
              childAspectRatio: 1.7,
              children: [
                StatTile(icon: Icons.toll, label: context.tr('credits'), value: '${credits['balance']}'),
                StatTile(icon: Icons.trending_down, label: context.tr('used_30d'), value: '${credits['used_30d']}'),
                StatTile(icon: Icons.attach_money, label: context.tr('cost_30d'), value: '\$${credits['cost_usd_30d']}'),
                StatTile(icon: Icons.timer_outlined, label: context.tr('minutes'), value: '${d['production_minutes']}'),
                StatTile(icon: Icons.sync, label: context.tr('in_progress'), value: '${projects['in_progress']}'),
                StatTile(icon: Icons.check_circle_outline, label: context.tr('completed'), value: '${projects['completed']}'),
                StatTile(icon: Icons.sd_storage_outlined, label: context.tr('storage'), value: bytes(d['storage_bytes'] as num)),
              ],
            ),
            SectionTitle(context.tr('shortcuts')),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12),
              child: Wrap(spacing: 8, runSpacing: 8, children: [
                ActionChip(avatar: const Icon(Icons.add), label: Text(context.tr('new_project')),
                    onPressed: () => openCreateProject(context)),
                ActionChip(avatar: const Icon(Icons.upload_file), label: Text(context.tr('upload_media')),
                    onPressed: () => onGo(2)),
                ActionChip(avatar: const Icon(Icons.movie_creation_outlined), label: Text(context.tr('rendering_center')),
                    onPressed: () => onGo(3)),
              ]),
            ),
            SectionTitle(context.tr('recent_projects')),
            if (recent.isEmpty)
              Padding(padding: const EdgeInsets.all(16), child: Text(context.tr('no_projects')))
            else
              for (final p in recent)
                ListTile(
                  leading: const Icon(Icons.movie_outlined),
                  title: Text(p['name'] ?? ''),
                  subtitle: Text(context.tr('type_${p['project_type']}')),
                  trailing: StatusChip(p['status'] ?? '', prefix: 'project_status_'),
                  onTap: () => Navigator.of(context)
                      .push(MaterialPageRoute(builder: (_) => ProjectDetailScreen(projectId: p['id'])))
                      .then((_) => reload()),
                ),
          ]);
        },
      ),
    );
  }
}
