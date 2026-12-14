import 'package:material_ui/material_ui.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../local/local_backend.dart';
import '../local/media_tools.dart';
import '../local/speech.dart';
import 'api.dart';
import 'l10n.dart';
import 'token_store.dart';
import 'uploader.dart';

/// App-wide state: language, server address, the signed-in user and the API client.
class AppState extends ChangeNotifier {
  AppState({required this.prefs, TokenStore? tokens, ApiClient? api, LocalBackend? local})
      : tokens = tokens ?? SecureTokenStore() {
    this.api = api ??
        ApiClient(baseUrl: prefs.getString('server') ?? defaultServer, tokens: this.tokens, onSignedOut: _signedOut);
    this.api.local = local ??
        LocalBackend(
          root: getApplicationSupportDirectory,
          tools: DeviceMediaTools(),
          speech: DeviceSpeech(),
          lang: () => lang,
        );
    this.api.useLocal = isLocal;
  }

  /// 'local' (the default): everything runs on the phone. 'server': an optional server of the user's own.
  String get mode => prefs.getString('mode') ?? 'local';
  bool get isLocal => mode != 'server';
  LocalBackend get local => api.local!;

  static const defaultServer = String.fromEnvironment('CCS_API', defaultValue: 'http://10.0.2.2:8000');

  /// Where the free server publishes its address (a JSON file {"url": ...}); empty when not set at build.
  static const discoveryUrl = String.fromEnvironment('CCS_DISCOVERY');

  /// The one-tap page that starts the free server (GitHub Codespaces); empty when not set at build.
  static const freeServerLink = String.fromEnvironment('CCS_SERVER_LINK');

  /// Turns what a person types into a server address: adds the scheme, drops spaces, "/api/v1" and the
  /// trailing slash. Local and numeric addresses get http://, names get https://.
  static String normalizeServer(String input) {
    var s = input.trim().replaceAll(RegExp(r'\s+'), '');
    if (s.isEmpty) return s;
    if (!RegExp(r'^[a-zA-Z][a-zA-Z0-9+.-]*://').hasMatch(s)) {
      final host = s.split('/').first.split(':').first.toLowerCase();
      final local = host == 'localhost' || RegExp(r'^[0-9.]+$').hasMatch(host) || host.endsWith('.local');
      s = '${local ? 'http' : 'https'}://$s';
    }
    s = s.replaceFirst(RegExp(r'/+$'), '');
    s = s.replaceFirst(RegExp(r'/api/v1$'), '');
    return s.replaceFirst(RegExp(r'/+$'), '');
  }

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
  bool get isGuest => me?['is_guest'] == true;

  /// null until checked; then whether the saved server answered.
  bool? serverOk;

  String t(String key, [Map<String, Object?> args = const {}]) => L10n.get(lang, key, args);

  Future<void> setLang(String l) async {
    await prefs.setString('lang', l);
    notifyListeners();
  }

  Future<void> setServer(String url) async {
    api.baseUrl = normalizeServer(url);
    await prefs.setString('server', api.baseUrl);
    serverOk = null;
    notifyListeners();
  }

  /// Checks the saved server; when it doesn't answer, looks for the address the free server published.
  /// Returns whether a working server is set.
  Future<bool> checkServer({bool discover = true}) async {
    var ok = await api.isServer(api.baseUrl);
    if (!ok && discover) ok = await findPublishedServer();
    serverOk = ok;
    notifyListeners();
    return ok;
  }

  /// Uses the address that the free server published, if it answers.
  Future<bool> findPublishedServer() async {
    if (discoveryUrl.isEmpty) return false;
    final url = await api.fetchPublishedServer(discoveryUrl);
    if (url == null || !await api.isServer(url)) return false;
    await setServer(url);
    serverOk = true;
    notifyListeners();
    return true;
  }

  Future<void> continueAsGuest() async {
    await api.guest(lang);
    await loadMe();
  }

  Future<void> finishOnboarding() async {
    await prefs.setBool('onboarded', true);
    notifyListeners();
  }

  /// Switches between working on the phone and using a server. On the phone there is no sign-in.
  Future<void> setMode(String m) async {
    await prefs.setString('mode', m);
    api.useLocal = isLocal;
    me = isLocal ? local.profile(prefs.getString('local_name') ?? '') : null;
    notifyListeners();
  }

  /// The name shown on the phone-only profile.
  Future<void> setLocalName(String name) async {
    await prefs.setString('local_name', name.trim());
    if (isLocal) me = local.profile(name.trim());
    notifyListeners();
  }

  /// True when stored tokens still work.
  Future<bool> restore() async {
    if (isLocal) {
      await local.ready();
      me = local.profile(prefs.getString('local_name') ?? '');
      notifyListeners();
      return true;
    }
    await checkServer();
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
    if (isLocal) return;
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
