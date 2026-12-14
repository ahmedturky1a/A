import 'dart:convert';

import 'package:ccs_mobile/core/api.dart';
import 'package:ccs_mobile/core/token_store.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

http.Response _json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

http.Response _err(int status, String code) => _json({
      'error': {'code': code, 'message': code, 'details': null, 'request_id': 'r1'}
    }, status);

Future<Object?> _caught(Future<Object?> f) async {
  try {
    await f;
    return null;
  } catch (e) {
    return e;
  }
}

void main() {
  test('an expired token is refreshed once for many calls, then each call is retried', () async {
    final tokens = MemoryTokenStore();
    await tokens.save('old', 's.r1');
    var refreshes = 0;
    final client = MockClient((req) async {
      if (req.url.path.endsWith('/auth/refresh')) {
        refreshes++;
        expect(jsonDecode(req.body)['refresh_token'], 's.r1');
        await Future<void>.delayed(const Duration(milliseconds: 20));
        return _json({'access_token': 'new', 'refresh_token': 's.r2', 'token_type': 'bearer', 'expires_in': 900});
      }
      if (req.headers['Authorization'] != 'Bearer new') return _err(401, 'token_expired');
      return _json({'ok': req.url.path});
    });
    final api = ApiClient(baseUrl: 'http://x', tokens: tokens, client: client);
    final results = await Future.wait([api.get('/a'), api.get('/b'), api.get('/c')]);
    expect(results.map((r) => r['ok']), ['/api/v1/a', '/api/v1/b', '/api/v1/c']);
    expect(refreshes, 1);
    expect(await tokens.refresh(), 's.r2');
  });

  test('a rejected refresh signs the user out', () async {
    final tokens = MemoryTokenStore();
    await tokens.save('old', 's.r1');
    var signedOut = false;
    final client = MockClient((req) async => req.url.path.endsWith('/auth/refresh')
        ? _err(401, 'refresh_reuse')
        : _err(401, 'token_expired'));
    final api = ApiClient(baseUrl: 'http://x', tokens: tokens, client: client, onSignedOut: () => signedOut = true);
    await expectLater(api.get('/a'), throwsA(isA<ApiException>().having((e) => e.code, 'code', 'token_expired')));
    expect(signedOut, isTrue);
    expect(await tokens.refresh(), isNull);
  });

  test('errors keep the server code and request id; idempotency and org headers are sent', () async {
    late http.Request seen;
    final client = MockClient((req) async {
      seen = req;
      return _err(409, 'conflict');
    });
    final api = ApiClient(baseUrl: 'http://x/', tokens: MemoryTokenStore(), client: client)..orgId = 'org1';
    final e = await _caught(api.post('/p', body: {'a': 1}, idempotencyKey: 'k'));
    expect(e, isA<ApiException>());
    expect((e as ApiException).code, 'conflict');
    expect(e.requestId, 'r1');
    expect(seen.headers['Idempotency-Key'], 'k');
    expect(seen.headers['X-Org-Id'], 'org1');
    expect(seen.url.toString(), 'http://x/api/v1/p');
  });

  test('no connection becomes a network error', () async {
    final api = ApiClient(
        baseUrl: 'http://x', tokens: MemoryTokenStore(), client: MockClient((_) async => throw http.ClientException('down')));
    await expectLater(api.get('/a'), throwsA(isA<ApiException>().having((e) => e.isNetwork, 'isNetwork', true)));
  });
}
