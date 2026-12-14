import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'l10n.dart';
import 'token_store.dart';
import 'uploader.dart';

/// App-wide state: language, server address, the signed-in user and the API client.
class AppState extends ChangeNotifier {
  AppState({required this.prefs, TokenStore? tokens, ApiClient? api})
      : tokens = tokens ?? SecureTokenStore() {
    this.api = api ??
        ApiClient(baseUrl: prefs.getString('server') ?? defaultServer, tokens: this.tokens, onSignedOut: _signedOut);
  }

  static const defaultServer = String.fromEnvironment('CCS_API', defaultValue: 'http://10.0.2.2:8000');

  final SharedPreferences prefs;
  final TokenStore tokens;
  late final ApiClient api;
  Map<String, dynamic>? me;

  Uploader get uploader => Uploader(api);

  String get lang => prefs.getString('lang') ?? 'ar';
  Locale get locale => Locale(lang);
  bool get onboarded => prefs.getBool('onboarded') ?? false;
  String get server => api.baseUrl;
  bool get signedIn => me != null;

  String t(String key, [Map<String, Object?> args = const {}]) => L10n.get(lang, key, args);

  Future<void> setLang(String l) async {
    await prefs.setString('lang', l);
    notifyListeners();
  }

  Future<void> setServer(String url) async {
    api.baseUrl = url.trim();
    await prefs.setString('server', api.baseUrl);
    notifyListeners();
  }

  Future<void> finishOnboarding() async {
    await prefs.setBool('onboarded', true);
    notifyListeners();
  }

  /// True when stored tokens still work.
  Future<bool> restore() async {
    if (await tokens.refresh() == null) return false;
    try {
      await loadMe();
      return true;
    } on ApiException {
      return false;
    }
  }

  Future<void> loadMe() async {
    me = Map<String, dynamic>.from(await api.get('/users/me'));
    notifyListeners();
  }

  Future<void> signOut({bool everywhere = false}) async {
    await api.logout(everywhere: everywhere);
    me = null;
    notifyListeners();
  }

  void _signedOut() {
    me = null;
    notifyListeners();
  }
}

class AppScope extends InheritedNotifier<AppState> {
  const AppScope({super.key, required AppState state, required super.child}) : super(notifier: state);

  static AppState of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<AppScope>()!.notifier!;

  static AppState read(BuildContext context) => context.getInheritedWidgetOfExactType<AppScope>()!.notifier!;
}

extension Tr on BuildContext {
  AppState get app => AppScope.of(this);
  String tr(String key, [Map<String, Object?> args = const {}]) => AppScope.of(this).t(key, args);
}
