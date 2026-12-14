import 'package:ccs_mobile/core/app_state.dart';
import 'package:ccs_mobile/core/l10n.dart';
import 'package:ccs_mobile/core/token_store.dart';
import 'package:ccs_mobile/main.dart';
import 'package:ccs_mobile/ui/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

Future<AppState> _state(Map<String, Object> prefs) async {
  SharedPreferences.setMockInitialValues(prefs);
  return AppState(prefs: await SharedPreferences.getInstance(), tokens: MemoryTokenStore());
}

void main() {
  test('Arabic and English have the same keys', () {
    expect(L10n.ar.keys.toSet().difference(L10n.en.keys.toSet()), isEmpty);
    expect(L10n.en.keys.toSet().difference(L10n.ar.keys.toSet()), isEmpty);
  });

  testWidgets('first launch shows onboarding, then goes straight into the app on the phone, with no sign-in',
      (tester) async {
    final state = await _state({});
    expect(state.isLocal, isTrue);
    expect(state.api.useLocal, isTrue);
    await tester.pumpWidget(CreativeStudioApp(state: state, skipRestore: true));
    await tester.pumpAndSettle();
    expect(find.text(L10n.ar['onb1_title']!), findsOneWidget);
    // restore() gives the phone-only profile without asking anything
    state.me = state.local.profile('');
    await tester.tap(find.text(L10n.ar['skip']!));
    await tester.pump();
    expect(find.byKey(const Key('email')), findsNothing);
    expect(find.text(L10n.ar['login']!), findsNothing);
    expect(state.signedIn, isTrue);
  });

  testWidgets('with a server chosen: the Arabic sign-in page right to left, and a button back to the phone',
      (tester) async {
    final state = await _state({'mode': 'server'});
    await tester.pumpWidget(CreativeStudioApp(state: state, skipRestore: true));
    await tester.pumpAndSettle();
    expect(find.text(L10n.ar['onb1_title']!), findsOneWidget);

    await tester.tap(find.text(L10n.ar['skip']!));
    await tester.pumpAndSettle();
    expect(find.text(L10n.ar['login']!), findsWidgets);
    expect(Directionality.of(tester.element(find.byKey(const Key('email')))), TextDirection.rtl);

    // an empty form is not sent
    await tester.ensureVisible(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(state.signedIn, isFalse);

    // one tap leaves the server and works on the phone
    await tester.ensureVisible(find.byKey(const Key('use_phone')));
    await tester.tap(find.byKey(const Key('use_phone')));
    await tester.pump();
    expect(state.isLocal, isTrue);
    expect(state.signedIn, isTrue);
  });

  test('typed server addresses are tidied up', () {
    expect(AppState.normalizeServer(' abc-def.trycloudflare.com/ '), 'https://abc-def.trycloudflare.com');
    expect(AppState.normalizeServer('192.168.1.20:8000'), 'http://192.168.1.20:8000');
    expect(AppState.normalizeServer('localhost:8000/api/v1/'), 'http://localhost:8000');
    expect(AppState.normalizeServer('https://x.example.com/api/v1'), 'https://x.example.com');
    expect(AppState.normalizeServer('HTTP://10.0.2.2:8000'), 'HTTP://10.0.2.2:8000');
  });

  testWidgets('sign-in page offers continue without an account, the logo, and help when the server is down',
      (tester) async {
    final state = await _state({'onboarded': true, 'mode': 'server'});
    await tester.pumpWidget(CreativeStudioApp(state: state, skipRestore: true));
    await tester.pumpAndSettle();
    expect(find.byType(AppLogo), findsOneWidget);
    await tester.ensureVisible(find.byKey(const Key('guest')));
    expect(find.text(L10n.ar['continue_as_guest']!), findsOneWidget);

    state.serverOk = false;
    state.notifyListeners();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('server_down_card')), findsOneWidget);
    await tester.tap(find.byKey(const Key('fix_connection')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('mode_switch')), findsOneWidget);
    expect(find.byKey(const Key('server_address')), findsOneWidget);
    // the help page can switch the app to the phone
    await tester.tap(find.text(L10n.ar['mode_phone']!));
    await tester.pump();
    expect(state.isLocal, isTrue);
    expect(find.byKey(const Key('server_address')), findsNothing);
    expect(find.text(L10n.ar['phone_explain']!), findsOneWidget);
  });

  testWidgets('switching to English lays the page out left to right', (tester) async {
    final state = await _state({'onboarded': true, 'lang': 'en', 'mode': 'server'});
    await tester.pumpWidget(CreativeStudioApp(state: state, skipRestore: true));
    await tester.pumpAndSettle();
    expect(find.text('Sign in'), findsWidgets);
    expect(Directionality.of(tester.element(find.byKey(const Key('email')))), TextDirection.ltr);
  });

  for (final textScale in [1.0, 1.3]) {
    testWidgets('dashboard tiles fit a small phone in Arabic (text size x$textScale)', (tester) async {
      tester.view.physicalSize = const Size(320, 640);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(MaterialApp(
        home: MediaQuery(
          data: MediaQueryData(size: const Size(320, 640), textScaler: TextScaler.linear(textScale)),
          child: Directionality(
            textDirection: TextDirection.rtl,
            child: Scaffold(
              body: ListView(children: [
                StatGrid(children: [
                  for (final l in ['الرصيد', 'المستخدم آخر 30 يوم', 'الكلفة آخر 30 يوم', 'دقائق الإنتاج'])
                    StatTile(icon: Icons.toll, label: l, value: '1234567.89'),
                ]),
              ]),
            ),
          ),
        ),
      ));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byType(StatTile), findsNWidgets(4));
    });
  }
}
