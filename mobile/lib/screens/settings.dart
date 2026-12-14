import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/format.dart';
import '../ui/widgets.dart';
import 'auth.dart';
import 'server_help.dart';

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final app = context.app;
    final me = app.me ?? {};
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('nav_settings'))),
      body: ListView(children: [
        SectionTitle(context.tr('account')),
        if (app.isLocal)
          ListTile(
            key: const Key('local_profile'),
            leading: const Icon(Icons.smartphone),
            title: Text((me['full_name'] as String?)?.isNotEmpty == true ? me['full_name'] : context.tr('on_this_phone')),
            subtitle: Text(context.tr('local_profile_hint')),
            trailing: const Icon(Icons.edit_outlined),
            onTap: () => _editName(context),
          )
        else if (app.isGuest)
          ListTile(
            key: const Key('guest_account'),
            leading: const Icon(Icons.person_add_alt_1_outlined),
            title: Text(context.tr('guest_account')),
            subtitle: Text(context.tr('guest_account_hint')),
            trailing: const Icon(Icons.chevron_right),
            onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SaveAccountScreen())),
          )
        else
          ListTile(
            leading: const Icon(Icons.person_outline),
            title: Text((me['full_name'] as String?)?.isNotEmpty == true ? me['full_name'] : (me['email'] ?? '')),
            subtitle: Text(me['email'] ?? '', textDirection: TextDirection.ltr),
          ),
        if (!app.isLocal && me['email_verified'] == false && !app.isGuest)
          ListTile(
            leading: const Icon(Icons.mark_email_unread_outlined),
            title: Text(context.tr('unverified')),
            trailing: const Icon(Icons.chevron_right),
            onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const VerifyEmailScreen())),
          ),
        ListTile(
          leading: const Icon(Icons.language),
          title: Text(context.tr('app_language')),
          trailing: SegmentedButton<String>(
            segments: [
              ButtonSegment(value: 'ar', label: Text(context.tr('arabic'))),
              ButtonSegment(value: 'en', label: Text(context.tr('english'))),
            ],
            selected: {app.lang},
            onSelectionChanged: (s) => app.setLang(s.first),
          ),
        ),
        ListTile(
          key: const Key('work_where'),
          leading: Icon(app.isLocal ? Icons.smartphone : Icons.dns_outlined),
          title: Text(context.tr('work_where')),
          subtitle: app.isLocal
              ? Text(context.tr('mode_phone'))
              : Text(app.server, textDirection: TextDirection.ltr),
          trailing: const Icon(Icons.chevron_right),
          onTap: () => openServerHelp(context),
        ),
        ListTile(
          leading: const Icon(Icons.toll),
          title: Text(context.tr('credits')),
          trailing: const Icon(Icons.chevron_right),
          onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const UsageScreen())),
        ),
        ListTile(
          leading: const Icon(Icons.hub_outlined),
          title: Text(context.tr('providers')),
          trailing: const Icon(Icons.chevron_right),
          onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const ProvidersScreen())),
        ),
        if (!app.isLocal) ...[
        ListTile(
          leading: const Icon(Icons.devices),
          title: Text(context.tr('sessions')),
          trailing: const Icon(Icons.chevron_right),
          onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SessionsScreen())),
        ),
        const Divider(),
        ListTile(
          leading: const Icon(Icons.logout),
          title: Text(context.tr('logout')),
          onTap: () async {
            if (app.isGuest && !await _confirmGuestSignOut(context)) return;
            await app.signOut();
          },
        ),
        ListTile(
          leading: Icon(Icons.phonelink_erase, color: Theme.of(context).colorScheme.error),
          title: Text(context.tr('logout_all')),
          onTap: () async {
            if (app.isGuest && !await _confirmGuestSignOut(context)) return;
            await app.signOut(everywhere: true);
          },
        ),
        ],
      ]),
    );
  }
}

Future<void> _editName(BuildContext context) async {
  final app = context.app;
  final c = TextEditingController(text: app.me?['full_name'] ?? '');
  final name = await showDialog<String>(
    context: context,
    builder: (d) => AlertDialog(
      title: Text(context.tr('your_name')),
      content: TextField(key: const Key('local_name'), controller: c, autofocus: true),
      actions: [
        TextButton(onPressed: () => Navigator.pop(d), child: Text(context.tr('cancel'))),
        TextButton(onPressed: () => Navigator.pop(d, c.text), child: Text(context.tr('save'))),
      ],
    ),
  );
  if (name != null) await app.setLocalName(name);
}

/// A guest account can't be opened again after signing out, so say so first.
Future<bool> _confirmGuestSignOut(BuildContext context) async {
  final r = await showDialog<bool>(
    context: context,
    builder: (d) => AlertDialog(
      title: Text(context.tr('guest_signout_title')),
      content: Text(context.tr('guest_signout_body')),
      actions: [
        TextButton(onPressed: () => Navigator.pop(d, false), child: Text(context.tr('cancel'))),
        TextButton(onPressed: () => Navigator.pop(d, true), child: Text(context.tr('logout'))),
      ],
    ),
  );
  return r == true;
}

class SessionsScreen extends StatelessWidget {
  const SessionsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('sessions'))),
      body: AsyncView<List>(
        load: () async => await api.get('/auth/sessions') as List,
        builder: (context, items, reload) => ListView(children: [
          for (final s in items)
            ListTile(
              leading: Icon(s['current'] == true ? Icons.smartphone : Icons.devices_other),
              title: Text((s['user_agent'] as String?)?.isNotEmpty == true ? s['user_agent'] : '-',
                  maxLines: 1, overflow: TextOverflow.ellipsis),
              subtitle: Text('${s['current'] == true ? '${context.tr('this_device')} · ' : ''}${s['ip']} · '
                  '${'${s['last_used_at']}'.split('.').first.replaceFirst('T', ' ')}'),
              trailing: s['current'] == true
                  ? null
                  : IconButton(
                      tooltip: context.tr('sign_out_device'),
                      icon: const Icon(Icons.close),
                      onPressed: () async {
                        try {
                          await api.delete('/auth/sessions/${s['id']}');
                          await reload();
                        } catch (e) {
                          if (context.mounted) toast(context, errorText(context, e));
                        }
                      },
                    ),
            ),
        ]),
      ),
    );
  }
}

class UsageScreen extends StatelessWidget {
  const UsageScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('credits'))),
      body: AsyncView<Map>(
        load: () async => await api.get('/billing/usage') as Map,
        builder: (context, u, reload) => ListView(children: [
          ListTile(title: Text(context.tr('credits')), trailing: Text('${u['credit_balance']}')),
          ListTile(title: Text(context.tr('used_30d')), trailing: Text('${u['credits_used']}')),
          ListTile(title: Text(context.tr('cost')), trailing: Text('\$${u['estimated_cost_usd']}')),
          ListTile(title: Text(context.tr('minutes')), trailing: Text(duration(u['render_seconds'] as num))),
          ListTile(title: Text(context.tr('storage')), trailing: Text(bytes(u['storage_bytes'] as num))),
          ListTile(title: Text(context.tr('completed')), trailing: Text('${u['jobs_succeeded']}')),
          ListTile(title: Text(context.tr('failed')), trailing: Text('${u['jobs_failed']}')),
        ]),
      ),
    );
  }
}

class ProvidersScreen extends StatelessWidget {
  const ProvidersScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('providers'))),
      body: AsyncView<Map>(
        load: () async => await api.get('/providers') as Map,
        builder: (context, d, reload) => ListView(children: [
          for (final p in d['providers'] as List)
            ListTile(
              leading: Icon(p['configured'] == true ? Icons.check_circle : Icons.radio_button_unchecked,
                  color: p['configured'] == true ? Colors.green : null),
              title: Text(p['name'] ?? p['id']),
              subtitle: Text([
                context.tr(p['configured'] == true ? 'connected' : 'not_connected'),
                if (p['missing'] is List && (p['missing'] as List).isNotEmpty) (p['missing'] as List).join(', '),
              ].join(' · ')),
            ),
        ]),
      ),
    );
  }
}
