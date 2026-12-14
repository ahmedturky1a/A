/// Runs the real app on an Android device or emulator against a real server.
/// CI starts the server on the host, which the emulator reaches at 10.0.2.2:
///   flutter test integration_test --dart-define=CCS_API=http://10.0.2.2:8000
/// It signs up through the screens, reads the dashboard from the server, then produces a video and downloads
/// it on the device, which proves the release manifest lets the app reach the network over plain http.
/// It then opens every tab, so a layout that does not fit the phone's screen fails the test.
/// Off a device (flutter test -d flutter-tester) it runs on a 360x640 screen with the tokens kept in memory.
library;

import 'dart:io';

import 'package:ccs_mobile/core/api.dart';
import 'package:ccs_mobile/core/app_state.dart';
import 'package:ccs_mobile/core/l10n.dart';
import 'package:ccs_mobile/core/token_store.dart';
import 'package:ccs_mobile/main.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

Future<void> _pumpUntil(WidgetTester t, Finder f, {int seconds = 60}) async {
  for (var i = 0; i < seconds * 4; i++) {
    await t.pump(const Duration(milliseconds: 250));
    if (f.evaluate().isNotEmpty) return;
  }
  fail('not found on screen: $f');
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('sign up on the device, see the dashboard, produce and download a video', (t) async {
    if (!Platform.isAndroid) {
      t.view.physicalSize = const Size(360, 640);
      t.view.devicePixelRatio = 1;
      addTearDown(t.view.reset);
    }
    final prefs = await SharedPreferences.getInstance();
    await prefs.clear();
    final state = AppState(prefs: prefs, tokens: Platform.isAndroid ? null : MemoryTokenStore());
    await state.tokens.clear();
    await t.pumpWidget(CreativeStudioApp(state: state));
    await _pumpUntil(t, find.text(L10n.ar['skip']!));

    await t.tap(find.text(L10n.ar['skip']!));
    await t.pumpAndSettle();
    await t.tap(find.text(L10n.ar['no_account']!));
    await t.pumpAndSettle();
    final email = 'device${DateTime.now().millisecondsSinceEpoch}@example.com';
    await t.enterText(find.byKey(const Key('name')), 'تجربة الجهاز');
    await t.enterText(find.byKey(const Key('email')), email);
    await t.enterText(find.byKey(const Key('password')), 'Passw0rd-123');
    await t.tap(find.byKey(const Key('submit')));

    // the dashboard's title is the user's name, and its figures come from the server
    await _pumpUntil(t, find.text('تجربة الجهاز'));
    await _pumpUntil(t, find.text(L10n.ar['credits']!));
    expect(state.signedIn, isTrue);

    final api = state.api;
    final project = await api.post('/projects', body: {
      'name': 'من الجهاز',
      'project_type': 'advertisement',
      'mode': 'automatic',
      'request_text': 'إعلان قصير لمتجر قهوة. قهوة طازجة كل صباح. زورونا اليوم.',
      'settings': {'duration_seconds': 6, 'quality': '720p', 'aspect_ratio': '9:16', 'platforms': ['whatsapp']},
    });
    final job = await api.post('/projects/${project['id']}/produce', body: {}, idempotencyKey: newIdempotencyKey());
    Map j = job;
    for (var i = 0; i < 300 && !{'succeeded', 'failed', 'dead_letter', 'cancelled'}.contains(j['status']); i++) {
      await Future<void>.delayed(const Duration(seconds: 2));
      j = await api.get('/jobs/${job['id']}');
    }
    expect(j['status'], 'succeeded', reason: '${j['error']}');
    final deliverables = await api.get('/projects/${project['id']}/deliverables') as List;
    final url = (await api.get('/media/${deliverables.first['id']}/download-url'))['url'] as String;
    final res = await HttpClient().getUrl(Uri.parse(url)).then((r) => r.close());
    final bytes = await res.fold<int>(0, (n, c) => n + c.length);
    expect(res.statusCode, 200);
    expect(bytes, greaterThan(10000));

    // every tab, with the finished project in it, fits the phone's screen
    for (final icon in [Icons.folder_outlined, Icons.perm_media_outlined, Icons.movie_creation_outlined,
        Icons.settings_outlined, Icons.space_dashboard_outlined]) {
      await t.tap(find.byIcon(icon));
      for (var i = 0; i < 12; i++) {
        await t.pump(const Duration(milliseconds: 250));
      }
      expect(t.takeException(), isNull, reason: 'tab $icon');
    }
    await t.tap(find.byIcon(Icons.folder_outlined));
    await _pumpUntil(t, find.text('من الجهاز'));
    await t.tap(find.text('من الجهاز'));
    for (var i = 0; i < 12; i++) {
      await t.pump(const Duration(milliseconds: 250));
    }
    expect(t.takeException(), isNull, reason: 'project page');
  }, timeout: const Timeout(Duration(minutes: 15)));
}
