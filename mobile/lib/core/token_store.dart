import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Where the access and refresh tokens live. The app uses the platform keystore; tests use memory.
abstract class TokenStore {
  Future<String?> access();
  Future<String?> refresh();
  Future<void> save(String access, String refresh);
  Future<void> clear();
}

class SecureTokenStore implements TokenStore {
  static const _s = FlutterSecureStorage();
  String? _access;

  @override
  Future<String?> access() async => _access ??= await _s.read(key: 'access');

  @override
  Future<String?> refresh() => _s.read(key: 'refresh');

  @override
  Future<void> save(String access, String refresh) async {
    _access = access;
    await _s.write(key: 'access', value: access);
    await _s.write(key: 'refresh', value: refresh);
  }

  @override
  Future<void> clear() async {
    _access = null;
    await _s.delete(key: 'access');
    await _s.delete(key: 'refresh');
  }
}

class MemoryTokenStore implements TokenStore {
  String? a, r;

  @override
  Future<String?> access() async => a;

  @override
  Future<String?> refresh() async => r;

  @override
  Future<void> save(String access, String refresh) async {
    a = access;
    r = refresh;
  }

  @override
  Future<void> clear() async => a = r = null;
}
