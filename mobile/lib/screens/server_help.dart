import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/app_state.dart';
import '../ui/widgets.dart';

/// Explains, in plain words, that the app needs its server, shows whether the saved one answers, and
/// offers the two ways to fix it: start the free server with one tap, or type an address.
class ServerHelpScreen extends StatefulWidget {
  const ServerHelpScreen({super.key});

  @override
  State<ServerHelpScreen> createState() => _ServerHelpScreenState();
}

class _ServerHelpScreenState extends State<ServerHelpScreen> {
  late final _address = TextEditingController(text: AppScope.read(context).server);
  bool _busy = false;

  Future<void> _run(Future<bool> Function() f, {String? okKey, String? failKey}) async {
    setState(() => _busy = true);
    try {
      final ok = await f();
      if (!mounted) return;
      _address.text = context.app.server;
      final key = ok ? okKey : failKey;
      if (key != null) toast(context, context.tr(key));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openFreeServer() async {
    final ok = await launchUrl(Uri.parse(AppState.freeServerLink), mode: LaunchMode.externalApplication);
    if (!ok && mounted) toast(context, context.tr('open_link_failed'));
  }

  @override
  Widget build(BuildContext context) {
    final app = context.app;
    final scheme = Theme.of(context).colorScheme;
    final ok = app.serverOk;
    final hasFree = AppState.freeServerLink.isNotEmpty;
    final hasFind = AppState.discoveryUrl.isNotEmpty;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('work_where'))),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        SegmentedButton<String>(
          key: const Key('mode_switch'),
          segments: [
            ButtonSegment(value: 'local', icon: const Icon(Icons.smartphone), label: Text(context.tr('mode_phone'))),
            ButtonSegment(value: 'server', icon: const Icon(Icons.dns_outlined), label: Text(context.tr('mode_server'))),
          ],
          selected: {app.isLocal ? 'local' : 'server'},
          onSelectionChanged: (s) async {
            await app.setMode(s.first);
            if (s.first == 'server' && app.serverOk == null) await app.checkServer();
          },
        ),
        const SizedBox(height: 16),
        if (app.isLocal) ...[
          Text(context.tr('phone_explain')),
          const SizedBox(height: 12),
          Text(context.tr('keep_open_note'), style: Theme.of(context).textTheme.bodySmall),
        ] else ..._serverSection(context, app, scheme, ok, hasFree, hasFind),
      ]),
    );
  }

  List<Widget> _serverSection(BuildContext context, AppState app, ColorScheme scheme, bool? ok, bool hasFree, bool hasFind) {
    return [
        Text(context.tr('server_advanced_note'), style: Theme.of(context).textTheme.bodySmall),
        const SizedBox(height: 8),
        Card(
          key: const Key('server_status'),
          child: ListTile(
            leading: Icon(
              ok == true ? Icons.check_circle : (ok == false ? Icons.error_outline : Icons.help_outline),
              color: ok == true ? Colors.green : (ok == false ? scheme.error : null),
            ),
            title: Text(context.tr(ok == true ? 'server_ok' : (ok == false ? 'server_down' : 'server_unknown'))),
            subtitle: Text(app.server, textDirection: TextDirection.ltr),
            trailing: TextButton(
              onPressed: _busy
                  ? null
                  : () => _run(() => app.checkServer(discover: false), okKey: 'server_ok', failKey: 'server_down'),
              child: Text(context.tr('test_connection')),
            ),
          ),
        ),
        if (_busy) const LinearProgressIndicator(),
        const SizedBox(height: 12),
        Text(context.tr('server_explain')),
        if (hasFree) ...[
          const SizedBox(height: 20),
          Text(context.tr('free_server_title'), style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          for (final (i, key) in ['free_step1', 'free_step2', 'free_step3'].indexed)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                CircleAvatar(radius: 12, child: Text('${i + 1}', style: const TextStyle(fontSize: 12))),
                const SizedBox(width: 10),
                Expanded(child: Text(context.tr(key))),
              ]),
            ),
          const SizedBox(height: 8),
          FilledButton.icon(
            key: const Key('start_free_server'),
            onPressed: _openFreeServer,
            icon: const Icon(Icons.rocket_launch_outlined),
            label: Text(context.tr('start_free_server')),
          ),
          const SizedBox(height: 6),
          Text(context.tr('free_server_note'), style: Theme.of(context).textTheme.bodySmall),
        ],
        if (hasFind) ...[
          const SizedBox(height: 8),
          OutlinedButton.icon(
            key: const Key('find_server'),
            onPressed: _busy
                ? null
                : () => _run(app.findPublishedServer, okKey: 'server_found', failKey: 'server_not_found'),
            icon: const Icon(Icons.search),
            label: Text(context.tr('find_server')),
          ),
        ],
        const SizedBox(height: 24),
        Text(context.tr('have_address'), style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        TextField(
          key: const Key('server_address'),
          controller: _address,
          textDirection: TextDirection.ltr,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: InputDecoration(labelText: context.tr('server_url'), hintText: 'https://…'),
        ),
        const SizedBox(height: 8),
        FilledButton.tonal(
          key: const Key('save_server'),
          onPressed: _busy
              ? null
              : () => _run(() async {
                    await app.setServer(_address.text);
                    return app.checkServer(discover: false);
                  }, okKey: 'server_ok', failKey: 'server_down'),
          child: Text(context.tr('save_and_test')),
        ),
    ];
  }
}

/// Shown on the sign-in page while the server doesn't answer.
class ServerDownCard extends StatelessWidget {
  const ServerDownCard({super.key});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Card(
      key: const Key('server_down_card'),
      color: scheme.errorContainer,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Icon(Icons.cloud_off, color: scheme.onErrorContainer),
            const SizedBox(width: 8),
            Expanded(
              child: Text(context.tr('server_down_short'),
                  style: TextStyle(color: scheme.onErrorContainer, fontWeight: FontWeight.w600)),
            ),
          ]),
          const SizedBox(height: 4),
          Text(context.tr('server_down_hint'), style: TextStyle(color: scheme.onErrorContainer)),
          Wrap(alignment: WrapAlignment.end, children: [
            TextButton(
              key: const Key('fix_connection'),
              onPressed: () => openServerHelp(context),
              child: Text(context.tr('fix_connection')),
            ),
            TextButton(
              key: const Key('use_phone_card'),
              onPressed: () => context.app.setMode('local'),
              child: Text(context.tr('use_phone')),
            ),
          ]),
        ]),
      ),
    );
  }
}

Future<void> openServerHelp(BuildContext context) =>
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => const ServerHelpScreen()));
