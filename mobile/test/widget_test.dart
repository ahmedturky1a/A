import 'package:ccs_mobile/core/app_state.dart';
import 'package:ccs_mobile/core/l10n.dart';
import 'package:ccs_mobile/core/token_store.dart';
import 'package:ccs_mobile/main.dart';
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

  testWidgets('first launch shows onboarding, then the Arabic sign-in page right to left', (tester) async {
    final state = await _state({});
    await tester.pumpWidget(CreativeStudioApp(state: state, skipRestore: true));
    await tester.pumpAndSettle();
    expect(find.text(L10n.ar['onb1_title']!), findsOneWidget);

    await tester.tap(find.text(L10n.ar['skip']!));
    await tester.pumpAndSettle();
    expect(find.text(L10n.ar['login']!), findsWidgets);
    expect(Directionality.of(tester.element(find.byKey(const Key('email')))), TextDirection.rtl);

    // an empty form is not sent
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(state.signedIn, isFalse);
  });

  testWidgets('switching to English lays the page out left to right', (tester) async {
    final state = await _state({'onboarded': true, 'lang': 'en'});
    await tester.pumpWidget(CreativeStudioApp(state: state, skipRestore: true));
    await tester.pumpAndSettle();
    expect(find.text('Sign in'), findsWidgets);
    expect(Directionality.of(tester.element(find.byKey(const Key('email')))), TextDirection.ltr);
  });
}
