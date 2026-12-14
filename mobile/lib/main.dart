import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'core/app_state.dart';
import 'screens/auth.dart';
import 'screens/home.dart';
import 'screens/onboarding.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final state = AppState(prefs: await SharedPreferences.getInstance());
  runApp(CreativeStudioApp(state: state));
}

class CreativeStudioApp extends StatefulWidget {
  const CreativeStudioApp({super.key, required this.state, this.skipRestore = false});

  final AppState state;
  final bool skipRestore;

  @override
  State<CreativeStudioApp> createState() => _CreativeStudioAppState();
}

class _CreativeStudioAppState extends State<CreativeStudioApp> {
  late bool _restoring = !widget.skipRestore;

  @override
  void initState() {
    super.initState();
    if (_restoring) {
      widget.state.restore().whenComplete(() {
        if (mounted) setState(() => _restoring = false);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AppScope(
      state: widget.state,
      child: ListenableBuilder(
        listenable: widget.state,
        builder: (context, _) {
          final s = widget.state;
          final seed = const Color(0xFFD97757);
          return MaterialApp(
            title: s.t('app_name'),
            debugShowCheckedModeBanner: false,
            locale: s.locale,
            supportedLocales: const [Locale('ar'), Locale('en')],
            localizationsDelegates: GlobalMaterialLocalizations.delegates,
            theme: ThemeData(colorScheme: ColorScheme.fromSeed(seedColor: seed)),
            darkTheme: ThemeData(colorScheme: ColorScheme.fromSeed(seedColor: seed, brightness: Brightness.dark)),
            home: _restoring
                ? const SplashScreen()
                : !s.onboarded
                    ? const OnboardingScreen()
                    : s.signedIn
                        ? const HomeShell()
                        : const LoginScreen(),
          );
        },
      ),
    );
  }
}
