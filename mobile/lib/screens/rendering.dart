import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../ui/widgets.dart';

bool jobActive(Map<String, dynamic> j) => const {'queued', 'running'}.contains(j['status']);

/// Every production job of the organisation with its real stages, refreshed every few seconds.
class RenderingCenterScreen extends StatelessWidget {
  const RenderingCenterScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('rendering_center'))),
      body: AsyncView<List<Map<String, dynamic>>>(
        pollEvery: const Duration(seconds: 3),
        load: () async {
          final page = await api.get('/jobs', query: {'limit': 50});
          return List<Map<String, dynamic>>.from((page['items'] as List).map((e) => Map<String, dynamic>.from(e)));
        },
        builder: (context, jobs, reload) => jobs.isEmpty
            ? ListView(children: [Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(context.tr('no_jobs'))))])
            : ListView(padding: const EdgeInsets.all(8), children: [
                for (final j in jobs) JobCard(job: j, onChanged: reload),
              ]),
      ),
    );
  }
}

class JobCard extends StatelessWidget {
  const JobCard({super.key, required this.job, this.onChanged, this.expanded = false});

  final Map<String, dynamic> job;
  final Future<void> Function()? onChanged;
  final bool expanded;

  Future<void> _act(BuildContext context, String action) async {
    try {
      await context.app.api.post('/jobs/${job['id']}/$action', body: action == 'retry' ? {} : null);
      await onChanged?.call();
    } catch (e) {
      if (context.mounted) toast(context, errorText(context, e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final stages = List<Map<String, dynamic>>.from((job['stages'] as List? ?? []).map((e) => Map<String, dynamic>.from(e)));
    final status = job['status'] as String;
    final progress = (job['progress'] as num? ?? 0).toDouble();
    final err = job['error'] is Map ? (job['error'] as Map)['message'] : null;
    return Card(
      child: InkWell(
        onTap: expanded
            ? null
            : () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => JobDetailScreen(jobId: job['id']))),
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Expanded(child: Text(job['kind'] ?? '', style: Theme.of(context).textTheme.titleSmall)),
              StatusChip(status),
            ]),
            const SizedBox(height: 6),
            LinearProgressIndicator(value: progress.clamp(0, 1)),
            const SizedBox(height: 4),
            Text([
              if (job['stage'] != null) '${context.tr('stage')}: ${stages.where((s) => s['name'] == job['stage']).map((s) => s['label']).firstOrNull ?? job['stage']}',
              '${(progress * 100).round()}%',
              '${context.tr('cost')}: ${job['cost_credits']}/${job['cost_estimate_credits']}',
            ].join(' · '), style: Theme.of(context).textTheme.bodySmall),
            if ((job['message'] ?? '').toString().isNotEmpty) Text(job['message'], style: Theme.of(context).textTheme.bodySmall),
            if (err != null) Text('$err', style: TextStyle(color: Theme.of(context).colorScheme.error)),
            if (expanded)
              for (final s in stages)
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(switch (s['status']) {
                    'succeeded' => Icons.check_circle,
                    'skipped' => Icons.redo,
                    'running' => Icons.autorenew,
                    'failed' => Icons.error,
                    _ => Icons.radio_button_unchecked,
                  }),
                  title: Text('${s['label'] ?? s['name']}'),
                  subtitle: s['error'] != null ? Text('${s['error']}') : null,
                  trailing: Text(context.tr('stage_${s['status']}')),
                ),
            Row(mainAxisAlignment: MainAxisAlignment.end, children: [
              if (jobActive(job))
                TextButton(onPressed: () => _act(context, 'cancel'), child: Text(context.tr('cancel_job'))),
              if (const {'failed', 'dead_letter', 'cancelled'}.contains(status))
                TextButton(onPressed: () => _act(context, 'retry'), child: Text(context.tr('retry_job'))),
            ]),
          ]),
        ),
      ),
    );
  }
}

class JobDetailScreen extends StatelessWidget {
  const JobDetailScreen({super.key, required this.jobId});

  final String jobId;

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('jobs'))),
      body: AsyncView<(Map<String, dynamic>, List)>(
        pollEvery: const Duration(seconds: 3),
        load: () async {
          final j = Map<String, dynamic>.from(await api.get('/jobs/$jobId'));
          final ev = await api.get('/jobs/$jobId/events') as List;
          return (j, ev);
        },
        builder: (context, d, reload) {
          final warnings = List.from((d.$1['result'] as Map?)?['warnings'] ?? []);
          return ListView(padding: const EdgeInsets.all(8), children: [
            JobCard(job: d.$1, onChanged: reload, expanded: true),
            if (warnings.isNotEmpty) ...[
              SectionTitle(context.tr('warnings')),
              for (final w in warnings) ListTile(dense: true, leading: const Icon(Icons.info_outline), title: Text('$w')),
            ],
            SectionTitle(context.tr('events')),
            for (final e in d.$2.reversed)
              ListTile(
                dense: true,
                title: Text('${e['message']}'),
                subtitle: Text('${e['at']}'.replaceFirst('T', ' ').split('.').first),
                leading: Icon(e['level'] == 'error' ? Icons.error_outline : Icons.notes),
              ),
          ]);
        },
      ),
    );
  }
}
