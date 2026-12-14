import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../ui/widgets.dart';

final _emailRe = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');

String? _checkPassword(BuildContext c, String? v) {
  final s = v ?? '';
  if (s.length < 10 || !s.contains(RegExp(r'[A-Za-z]')) || !s.contains(RegExp(r'\d'))) return c.tr('password_rule');
  return null;
}

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _form = GlobalKey<FormState>();
  final _email = TextEditingController();
  final _password = TextEditingController();
  final _name = TextEditingController();
  bool _register = false;
  bool _busy = false;
  String? _error;

  Future<void> _submit() async {
    if (!_form.currentState!.validate()) return;
    final app = context.app;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_register) {
        await app.api.register(_email.text.trim(), _password.text, _name.text.trim());
      } else {
        await app.api.login(_email.text.trim(), _password.text);
      }
      await app.loadMe();
    } catch (e) {
      if (mounted) setState(() => _error = errorText(context, e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(actions: [
        IconButton(
          tooltip: context.tr('server_url'),
          icon: const Icon(Icons.dns_outlined),
          onPressed: () => showServerDialog(context),
        ),
        TextButton(
          onPressed: () => context.app.setLang(context.app.lang == 'ar' ? 'en' : 'ar'),
          child: Text(context.app.lang == 'ar' ? 'English' : 'العربية'),
        ),
      ]),
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: Form(
              key: _form,
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Icon(Icons.movie_filter, size: 56, color: Theme.of(context).colorScheme.primary),
                const SizedBox(height: 8),
                Text(context.tr('app_name'), textAlign: TextAlign.center, style: Theme.of(context).textTheme.headlineSmall),
                Text(context.tr('tagline'), textAlign: TextAlign.center),
                const SizedBox(height: 24),
                if (_register)
                  TextFormField(
                    key: const Key('name'),
                    controller: _name,
                    decoration: InputDecoration(labelText: context.tr('full_name')),
                  ),
                TextFormField(
                  key: const Key('email'),
                  controller: _email,
                  keyboardType: TextInputType.emailAddress,
                  textDirection: TextDirection.ltr,
                  decoration: InputDecoration(labelText: context.tr('email')),
                  validator: (v) => _emailRe.hasMatch((v ?? '').trim()) ? null : context.tr('email'),
                ),
                TextFormField(
                  key: const Key('password'),
                  controller: _password,
                  obscureText: true,
                  textDirection: TextDirection.ltr,
                  decoration: InputDecoration(labelText: context.tr('password'),
                      helperText: _register ? context.tr('password_rule') : null),
                  validator: (v) => _register ? _checkPassword(context, v) : ((v ?? '').isEmpty ? context.tr('password') : null),
                ),
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
                  ),
                const SizedBox(height: 20),
                FilledButton(
                  key: const Key('submit'),
                  onPressed: _busy ? null : _submit,
                  child: _busy
                      ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                      : Text(context.tr(_register ? 'register' : 'login')),
                ),
                TextButton(
                  onPressed: () => setState(() => _register = !_register),
                  child: Text(context.tr(_register ? 'have_account' : 'no_account')),
                ),
                if (!_register)
                  TextButton(
                    onPressed: () => Navigator.of(context)
                        .push(MaterialPageRoute(builder: (_) => ForgotPasswordScreen(email: _email.text))),
                    child: Text(context.tr('forgot_password')),
                  ),
              ]),
            ),
          ),
        ),
      ),
    );
  }
}

Future<void> showServerDialog(BuildContext context) async {
  final app = context.app;
  final c = TextEditingController(text: app.server);
  final ok = await showDialog<bool>(
    context: context,
    builder: (d) => AlertDialog(
      title: Text(context.tr('server_url')),
      content: TextField(controller: c, textDirection: TextDirection.ltr, keyboardType: TextInputType.url),
      actions: [
        TextButton(onPressed: () => Navigator.pop(d, false), child: Text(context.tr('cancel'))),
        FilledButton(onPressed: () => Navigator.pop(d, true), child: Text(context.tr('save'))),
      ],
    ),
  );
  if (ok == true) await app.setServer(c.text);
}

/// Forgot password: ask for the link, then set a new password with the code from the email.
class ForgotPasswordScreen extends StatefulWidget {
  const ForgotPasswordScreen({super.key, this.email = ''});

  final String email;

  @override
  State<ForgotPasswordScreen> createState() => _ForgotPasswordScreenState();
}

class _ForgotPasswordScreenState extends State<ForgotPasswordScreen> {
  late final _email = TextEditingController(text: widget.email);
  final _token = TextEditingController();
  final _password = TextEditingController();
  bool _sent = false;
  bool _busy = false;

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

  @override
  Widget build(BuildContext context) {
    final api = context.app.api;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('forgot_password'))),
      body: ListView(padding: const EdgeInsets.all(24), children: [
        TextField(
          controller: _email,
          textDirection: TextDirection.ltr,
          decoration: InputDecoration(labelText: context.tr('email')),
        ),
        const SizedBox(height: 12),
        FilledButton.tonal(
          onPressed: _busy
              ? null
              : () => _run(() async {
                    await api.post('/auth/forgot-password', body: {'email': _email.text.trim()});
                    setState(() => _sent = true);
                    if (mounted) toast(this.context, this.context.tr('reset_sent'));
                  }),
          child: Text(context.tr('send_link')),
        ),
        if (_sent) ...[
          const SizedBox(height: 24),
          Text(context.tr('reset_password'), style: Theme.of(context).textTheme.titleMedium),
          TextField(controller: _token, decoration: InputDecoration(labelText: context.tr('token_from_email'))),
          TextField(
            controller: _password,
            obscureText: true,
            decoration: InputDecoration(labelText: context.tr('new_password'), helperText: context.tr('password_rule')),
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: _busy
                ? null
                : () => _run(() async {
                      await api.post('/auth/reset-password',
                          body: {'token': _token.text.trim(), 'new_password': _password.text});
                      if (!mounted) return;
                      toast(this.context, this.context.tr('password_changed'));
                      Navigator.pop(this.context);
                    }),
            child: Text(context.tr('save')),
          ),
        ],
      ]),
    );
  }
}

/// Shown from Settings while the email is unconfirmed.
class VerifyEmailScreen extends StatefulWidget {
  const VerifyEmailScreen({super.key});

  @override
  State<VerifyEmailScreen> createState() => _VerifyEmailScreenState();
}

class _VerifyEmailScreenState extends State<VerifyEmailScreen> {
  final _token = TextEditingController();
  bool _busy = false;

  @override
  Widget build(BuildContext context) {
    final app = context.app;
    return Scaffold(
      appBar: AppBar(title: Text(context.tr('verify_email'))),
      body: ListView(padding: const EdgeInsets.all(24), children: [
        Text(context.tr('verify_hint')),
        TextField(controller: _token, decoration: InputDecoration(labelText: context.tr('token_from_email'))),
        const SizedBox(height: 12),
        FilledButton(
          onPressed: _busy
              ? null
              : () async {
                  setState(() => _busy = true);
                  try {
                    await app.api.post('/auth/verify-email', body: {'token': _token.text.trim()});
                    await app.loadMe();
                    if (!context.mounted) return;
                    toast(context, context.tr('verified'));
                    Navigator.pop(context);
                  } catch (e) {
                    if (context.mounted) toast(context, errorText(context, e));
                  } finally {
                    if (mounted) setState(() => _busy = false);
                  }
                },
          child: Text(context.tr('confirm')),
        ),
        TextButton(
          onPressed: () async {
            try {
              await app.api.post('/auth/resend-verification');
              if (context.mounted) toast(context, context.tr('reset_sent'));
            } catch (e) {
              if (context.mounted) toast(context, errorText(context, e));
            }
          },
          child: Text(context.tr('resend')),
        ),
      ]),
    );
  }
}
