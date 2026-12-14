import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

import '../local/local_backend.dart';
import 'token_store.dart';

/// An error returned by the API in its standard shape: {"error": {code, message, details, request_id}}.
class ApiException implements Exception {
  ApiException(this.status, this.code, this.message, {this.details, this.requestId});

  final int status;
  final String code;
  final String message;
  final Object? details;
  final String? requestId;

  bool get isNetwork => status == 0;

  @override
  String toString() => 'ApiException($status, $code): $message';
}

String newIdempotencyKey() {
  final r = Random.secure();
  return List.generate(16, (_) => r.nextInt(256).toRadixString(16).padLeft(2, '0')).join();
}

/// REST client for /api/v1. Adds the bearer token, refreshes it once when it expires (one refresh at a
/// time even when many calls fail together), and turns error bodies into [ApiException].
class ApiClient {
  ApiClient({required this.baseUrl, required this.tokens, http.Client? client, this.onSignedOut})
      : _http = client ?? http.Client();

  String baseUrl;
  final TokenStore tokens;
  final http.Client _http;
  final void Function()? onSignedOut;
  Future<bool>? _refreshing;
  String? orgId;

  /// The server inside the app. When [useLocal] is true every call goes to it and nothing leaves the phone.
  LocalBackend? local;
  bool useLocal = false;

  Uri uri(String path, [Map<String, dynamic>? query]) {
    final base = baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;
    final q = query?.map((k, v) => MapEntry(k, '$v'))?..removeWhere((k, v) => v == 'null');
    return Uri.parse('$base/api/v1$path').replace(queryParameters: (q == null || q.isEmpty) ? null : q);
  }

  Future<dynamic> get(String path, {Map<String, dynamic>? query}) => _call('GET', path, query: query);

  Future<dynamic> post(String path, {Object? body, String? idempotencyKey}) =>
      _call('POST', path, body: body, idempotencyKey: idempotencyKey);

  Future<dynamic> put(String path, {Object? body}) => _call('PUT', path, body: body);

  Future<dynamic> patch(String path, {Object? body}) => _call('PATCH', path, body: body);

  Future<dynamic> delete(String path) => _call('DELETE', path);

  /// Sign-in calls: they set the tokens instead of using them.
  Future<void> login(String email, String password) async {
    final t = await _call('POST', '/auth/login', body: {'email': email, 'password': password}, auth: false);
    await tokens.save(t['access_token'], t['refresh_token']);
  }

  Future<void> register(String email, String password, String name) async {
    final t = await _call('POST', '/auth/register',
        body: {'email': email, 'password': password, 'full_name': name}, auth: false);
    await tokens.save(t['access_token'], t['refresh_token']);
  }

  /// "Continue without an account": the server makes a guest account and signs it in.
  Future<void> guest(String locale) async {
    final t = await _call('POST', '/auth/guest', body: {'locale': locale}, auth: false);
    await tokens.save(t['access_token'], t['refresh_token']);
  }

  /// True when [base] answers /health like this app's server does.
  Future<bool> isServer(String base, {Duration timeout = const Duration(seconds: 8)}) async {
    try {
      final b = base.endsWith('/') ? base.substring(0, base.length - 1) : base;
      final r = await _http.get(Uri.parse('$b/health')).timeout(timeout);
      if (r.statusCode != 200) return false;
      final j = jsonDecode(utf8.decode(r.bodyBytes));
      return j is Map && j['status'] == 'ok';
    } catch (_) {
      return false;
    }
  }

  /// Reads the address that the free server publishes when it starts (see .devcontainer/start.sh).
  Future<String?> fetchPublishedServer(String discoveryUrl) async {
    try {
      final r = await _http.get(Uri.parse(discoveryUrl), headers: {
        'Accept': 'application/vnd.github.raw+json',
        'Cache-Control': 'no-cache',
      }).timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return null;
      final j = jsonDecode(utf8.decode(r.bodyBytes));
      final url = j is Map ? j['url'] : null;
      return url is String && url.startsWith('https://') ? url : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> logout({bool everywhere = false}) async {
    try {
      await _call('POST', everywhere ? '/auth/logout-all' : '/auth/logout', retryAuth: false);
    } on ApiException {
      // the session may already be gone; signing out locally is what matters
    }
    await tokens.clear();
  }

  /// PUT of raw bytes to a signed part URL (S3 or the server's local storage). No bearer token: the
  /// signature in the URL is the permission.
  Future<String?> putPart(String url, List<int> bytes) async {
    final http.Response r;
    try {
      r = await _http.put(Uri.parse(url), body: bytes, headers: {'Content-Type': 'application/octet-stream'})
          .timeout(const Duration(minutes: 5));
    } on Exception catch (e) {
      throw ApiException(0, 'network', 'Network error: $e');
    }
    if (r.statusCode >= 300) throw _error(r);
    return r.headers['etag'];
  }

  Future<dynamic> _call(String method, String path,
      {Map<String, dynamic>? query, Object? body, String? idempotencyKey, bool auth = true, bool retryAuth = true}) async {
    if (useLocal && local != null) {
      final r = await local!.handle(method, path, query: query, body: body);
      // a copy, as a server would send, so a screen can't change the stored data by accident
      return r == null ? null : jsonDecode(jsonEncode(r));
    }
    final headers = <String, String>{'Accept': 'application/json'};
    if (body != null) headers['Content-Type'] = 'application/json';
    if (idempotencyKey != null) headers['Idempotency-Key'] = idempotencyKey;
    if (orgId != null) headers['X-Org-Id'] = orgId!;
    if (auth) {
      final access = await tokens.access();
      if (access != null) headers['Authorization'] = 'Bearer $access';
    }
    final req = http.Request(method, uri(path, query))..headers.addAll(headers);
    if (body != null) req.body = jsonEncode(body);
    final http.Response r;
    try {
      r = await http.Response.fromStream(await _http.send(req)).timeout(const Duration(seconds: 60));
    } on Exception catch (e) {
      throw ApiException(0, 'network', 'Could not reach the server: $e');
    }
    if (r.statusCode == 401 && auth && retryAuth) {
      final e = _error(r);
      if (e.code == 'token_expired' || e.code == 'invalid_token') {
        if (await _refresh()) {
          return _call(method, path, query: query, body: body, idempotencyKey: idempotencyKey, retryAuth: false);
        }
      }
      await tokens.clear();
      onSignedOut?.call();
      throw e;
    }
    if (r.statusCode >= 400) throw _error(r);
    if (r.statusCode == 204 || r.body.isEmpty) return null;
    return jsonDecode(utf8.decode(r.bodyBytes));
  }

  Future<bool> _refresh() {
    return _refreshing ??= () async {
      try {
        final rt = await tokens.refresh();
        if (rt == null) return false;
        final t = await _call('POST', '/auth/refresh', body: {'refresh_token': rt}, auth: false);
        await tokens.save(t['access_token'], t['refresh_token']);
        return true;
      } on ApiException {
        return false;
      } finally {
        _refreshing = null;
      }
    }();
  }

  ApiException _error(http.Response r) {
    try {
      final e = (jsonDecode(utf8.decode(r.bodyBytes)) as Map)['error'] as Map;
      return ApiException(r.statusCode, '${e['code']}', '${e['message']}',
          details: e['details'], requestId: e['request_id'] as String?);
    } catch (_) {
      return ApiException(r.statusCode, 'http_${r.statusCode}', r.reasonPhrase ?? 'Request failed');
    }
  }
}
