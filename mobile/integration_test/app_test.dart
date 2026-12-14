/// Runs the real app on an Android device or emulator. The first test needs no server at all: it makes a
/// video with the phone's own processor (FFmpeg) and voices, plays it, and prints one frame of it (base64
/// between FRAME-BEGIN and FRAME-END) so the Arabic text can be looked at. The others use a real server.
/// CI starts the server on the host, which the emulator reaches at 10.0.2.2:
///   flutter test integration_test --dart-define=CCS_API=http://10.0.2.2:8000
/// It signs up through the screens, reads the dashboard from the server, then produces a video and downloads
/// it on the device, which proves the release manifest lets the app reach the network over plain http.
/// It then opens every tab, so a layout that does not fit the phone's screen fails the test.
/// Off a device (flutter test -d flutter-tester) it runs on a 360x640 screen with the tokens kept in memory.
library;

import 'dart:convert';
import 'dart:io';

import 'package:ccs_mobile/core/api.dart';
import 'package:ccs_mobile/core/app_state.dart';
import 'package:ccs_mobile/core/l10n.dart';
import 'package:ccs_mobile/core/token_store.dart';
import 'package:ccs_mobile/core/xfile_source.dart';
import 'package:ccs_mobile/local/media_tools.dart';
import 'package:ccs_mobile/main.dart';
import 'package:cross_file/cross_file.dart';
import 'package:path_provider/path_provider.dart';
import 'package:video_player/video_player.dart';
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

Future<void> _tapVisible(WidgetTester t, Finder f, {bool settle = true}) async {
  await t.ensureVisible(f);
  await t.pumpAndSettle();
  await t.tap(f);
  if (settle) await t.pumpAndSettle();
}

Future<void> _wait(WidgetTester t, [int quarterSeconds = 12]) async {
  for (var i = 0; i < quarterSeconds; i++) {
    await t.pump(const Duration(milliseconds: 250));
  }
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('on the phone with no server: no sign-in, make a video with the phone, play it', (t) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.clear();
    final state = AppState(prefs: prefs, tokens: MemoryTokenStore());
    expect(state.isLocal, isTrue);
    await t.pumpWidget(CreativeStudioApp(state: state));
    await _pumpUntil(t, find.text(L10n.ar['skip']!));
    await t.tap(find.text(L10n.ar['skip']!));
    await t.pumpAndSettle();
    // straight into the app: the dashboard, no sign-in page and no server message
    await _pumpUntil(t, find.text(L10n.ar['credits']!));
    expect(find.byKey(const Key('server_down_card')), findsNothing);
    expect(find.byKey(const Key('email')), findsNothing);
    expect(find.text('∞'), findsWidgets);

    final api = state.api;
    final tools = DeviceMediaTools();
    final tmp = await getTemporaryDirectory();
    final clip = '${tmp.path}/clip.mp4';
    await tools.ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=25:duration=4', '-f', 'lavfi', '-i',
        'sine=frequency=330:duration=4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', clip]);
    final project = await api.post('/projects', body: {
      'name': 'من الهاتف',
      'project_type': 'advertisement',
      'mode': 'automatic',
      'settings': {'language': 'ar'},
    });
    final id = project['id'];
    final m = await state.uploader.upload(XFileSource(XFile(clip), 'clip.mp4', await File(clip).length()), projectId: id);
    expect(m['duration_seconds'], closeTo(4, 0.3));
    await api.patch('/projects/$id', body: {
      'request_text': 'أهلاً بكم في مقهى الصباح. قهوة طازجة كل يوم. زورونا اليوم.',
      'settings': {'duration_seconds': 12, 'quality': '720p', 'aspect_ratio': '9:16', 'platforms': ['whatsapp']},
    });
    final job = await api.post('/projects/$id/produce', body: {}, idempotencyKey: newIdempotencyKey());
    Map j = job;
    final watch = Stopwatch()..start();
    for (var i = 0; i < 600 && !{'succeeded', 'failed', 'cancelled'}.contains(j['status']); i++) {
      await t.pump(const Duration(milliseconds: 500));
      j = await api.get('/jobs/${job['id']}');
    }
    final events = await api.get('/jobs/${job['id']}/events');
    // ignore: avoid_print
    print('PHONE-JOB ${j['status']} in ${watch.elapsed.inSeconds}s; stages '
        '${[for (final s in j['stages']) '${s['name']}=${s['status']}']}; warnings ${j['result']?['warnings']}');
    expect(j['status'], 'succeeded', reason: '$events');
    final deliverables = await api.get('/projects/$id/deliverables') as List;
    final path = deliverables.first['path'] as String;
    final info = await tools.probe(path);
    expect((info.width, info.height), (720, 1280));
    expect(info.hasAudio, isTrue);
    expect(info.duration, greaterThan(9));

    // one frame from the title scene and one from the clip, small, for a person to look at
    final frame = '${tmp.path}/frame.jpg';
    await tools.ffmpeg(['-ss', '1.2', '-i', path, '-frames:v', '1', '-vf', 'scale=270:-2', '-q:v', '5', frame]);
    final b64 = base64Encode(await File(frame).readAsBytes());
    // ignore: avoid_print
    print('FRAME-BEGIN');
    for (var i = 0; i < b64.length; i += 800) {
      // ignore: avoid_print
      print('FRAME:${b64.substring(i, i + 800 > b64.length ? b64.length : i + 800)}');
    }
    // ignore: avoid_print
    print('FRAME-END');

    // the project page lists the video; it plays on the phone
    await t.tap(find.byIcon(Icons.folder_outlined));
    await _pumpUntil(t, find.text('من الهاتف'));
    await t.tap(find.text('من الهاتف'));
    await _wait(t);
    await _tapVisible(t, find.text(L10n.ar['deliverables']!), settle: false);
    await _wait(t);
    await _pumpUntil(t, find.byKey(Key('play_${deliverables.first['id']}')));
    await t.tap(find.byKey(Key('play_${deliverables.first['id']}')));
    await _pumpUntil(t, find.byType(VideoPlayer), seconds: 30);
    await _wait(t, 8);
    expect(t.takeException(), isNull);
    Navigator.of(t.element(find.byType(VideoPlayer))).pop();
    await _wait(t);

    // every tab fits the phone's screen
    Navigator.of(t.element(find.byType(TabBar))).pop();
    await t.pumpAndSettle();
    for (final icon in [Icons.perm_media_outlined, Icons.movie_creation_outlined, Icons.settings_outlined,
        Icons.space_dashboard_outlined]) {
      await t.tap(find.byIcon(icon));
      await _wait(t);
      expect(t.takeException(), isNull, reason: 'tab $icon');
    }
  }, skip: !Platform.isAndroid, timeout: const Timeout(Duration(minutes: 10)));

  testWidgets('sign up on the device, see the dashboard, produce and download a video', (t) async {
    if (!Platform.isAndroid) {
      t.view.physicalSize = const Size(360, 640);
      t.view.devicePixelRatio = 1;
      addTearDown(t.view.reset);
    }
    final prefs = await SharedPreferences.getInstance();
    await prefs.clear();
    await prefs.setString('mode', 'server');
    final state = AppState(prefs: prefs, tokens: Platform.isAndroid ? null : MemoryTokenStore());
    await state.tokens.clear();
    await t.pumpWidget(CreativeStudioApp(state: state));
    await _pumpUntil(t, find.text(L10n.ar['skip']!));

    await t.tap(find.text(L10n.ar['skip']!));
    await t.pumpAndSettle();
    await _tapVisible(t, find.text(L10n.ar['no_account']!));
    final email = 'device${DateTime.now().millisecondsSinceEpoch}@example.com';
    await t.enterText(find.byKey(const Key('name')), 'تجربة الجهاز');
    await t.enterText(find.byKey(const Key('email')), email);
    await t.enterText(find.byKey(const Key('password')), 'Passw0rd-123');
    await _tapVisible(t, find.byKey(const Key('submit')), settle: false);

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

  testWidgets('with a wrong server address: fix it from the help page, continue as a guest, then save the account',
      (t) async {
    if (!Platform.isAndroid) {
      t.view.physicalSize = const Size(360, 640);
      t.view.devicePixelRatio = 1;
      addTearDown(t.view.reset);
    }
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    await prefs.clear();
    await prefs.setBool('onboarded', true);
    await prefs.setString('mode', 'server');
    await prefs.setString('server', 'http://127.0.0.1:9');
    final state = AppState(prefs: prefs, tokens: Platform.isAndroid ? null : MemoryTokenStore());
    await state.tokens.clear();
    await t.pumpWidget(CreativeStudioApp(state: state));

    // the page says the server is not connected and leads to the help page
    await _pumpUntil(t, find.byKey(const Key('server_down_card')));
    await _tapVisible(t, find.byKey(const Key('fix_connection')));
    expect(find.byKey(const Key('mode_switch')), findsOneWidget);
    await t.enterText(find.byKey(const Key('server_address')), ' ${AppState.defaultServer}/api/v1/ ');
    await _tapVisible(t, find.byKey(const Key('save_server')), settle: false);
    await _pumpUntil(t, find.text(L10n.ar['server_ok']!));
    expect(state.server, AppState.defaultServer);
    expect(state.serverOk, isTrue);
    Navigator.of(t.element(find.byKey(const Key('server_address')))).pop();
    await t.pumpAndSettle();
    expect(find.byKey(const Key('server_down_card')), findsNothing);

    // continue without an account
    await _tapVisible(t, find.byKey(const Key('guest')), settle: false);
    await _pumpUntil(t, find.text(L10n.ar['credits']!));
    expect(state.signedIn && state.isGuest, isTrue);

    // Settings offers to save the guest account; saving keeps the same account
    await t.tap(find.byIcon(Icons.settings_outlined));
    await _wait(t);
    await _tapVisible(t, find.byKey(const Key('guest_account')));
    final email = 'guest${DateTime.now().millisecondsSinceEpoch}@example.com';
    await t.enterText(find.byKey(const Key('save_email')), email);
    await t.enterText(find.byKey(const Key('save_password')), 'Passw0rd-123');
    await _tapVisible(t, find.byKey(const Key('save_account')), settle: false);
    // the save page closes and Settings shows the saved account instead of the guest row
    for (var i = 0; i < 240 && (state.isGuest || find.byKey(const Key('save_email')).evaluate().isNotEmpty); i++) {
      await t.pump(const Duration(milliseconds: 250));
    }
    expect(state.isGuest, isFalse);
    await _wait(t);
    expect(find.byKey(const Key('guest_account')), findsNothing);
    expect(find.text(email), findsWidgets);
    expect(t.takeException(), isNull);
    FocusManager.instance.primaryFocus?.unfocus();
    await t.pumpAndSettle();
  }, timeout: const Timeout(Duration(minutes: 5)));
}
