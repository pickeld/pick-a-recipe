import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Access/refresh pair issued by the backend's mobile auth endpoints.
class AuthTokens {
  const AuthTokens({required this.accessToken, required this.refreshToken});

  final String accessToken;
  final String refreshToken;
}

/// Narrow contract over secure storage so tests can swap in an in-memory
/// implementation instead of driving a platform channel.
abstract interface class SecureKeyValueStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

/// Keystore-backed implementation.
///
/// The [AndroidOptions] defaults encrypt values with AES-GCM under a key
/// wrapped by RSA-OAEP in the Android keystore. The old
/// `encryptedSharedPreferences` flag is deprecated and ignored, so it is
/// deliberately not passed.
class KeystoreKeyValueStore implements SecureKeyValueStore {
  const KeystoreKeyValueStore();

  static const FlutterSecureStorage _storage = FlutterSecureStorage();

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) =>
      _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);
}

/// Holds the token pair between launches.
///
/// Never use shared preferences for these: they are readable by anything that
/// gains access to the app's data directory on a rooted device.
///
/// Operations run one at a time, so a refresh that answers late can check
/// what is stored and write in one step, and cannot put a pair back after a
/// sign-out or a server switch.
class TokenStore {
  TokenStore(this._store);

  static const String _accessKey = 'auth.access_token';
  static const String _refreshKey = 'auth.refresh_token';

  final SecureKeyValueStore _store;
  Future<void> _tail = Future<void>.value();
  int _session = 0;

  Future<T> _serial<T>(Future<T> Function() operation) {
    final Future<T> result = _tail.then((_) => operation());
    _tail = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  /// Both halves are required — a lone access token cannot be renewed, and a
  /// lone refresh token means the pair was written only partially.
  Future<AuthTokens?> read() => _serial(_read);

  /// The stored pair, with the sign-in it belongs to.
  ///
  /// [session] changes whenever a pair is saved or cleared, and stays the same
  /// across [replace], which only rotates the current sign-in's pair.
  Future<({AuthTokens? tokens, int session})> readSession() =>
      _serial(() async => (tokens: await _read(), session: _session));

  Future<void> save(AuthTokens tokens) => _serial(() {
        _session++;
        return _write(tokens);
      });

  Future<void> clear() => _serial(() {
        _session++;
        return _delete();
      });

  /// Stores [next] only if [previous] is still the stored pair.
  Future<bool> replace(AuthTokens previous, AuthTokens next) =>
      _serial(() async {
        if ((await _read())?.refreshToken != previous.refreshToken) {
          return false;
        }
        await _write(next);
        return true;
      });

  /// Clears the pair only if [expected] is still the stored one.
  Future<bool> clearIf(AuthTokens expected) => _serial(() async {
        if ((await _read())?.refreshToken != expected.refreshToken) {
          return false;
        }
        _session++;
        await _delete();
        return true;
      });

  Future<AuthTokens?> _read() async {
    final String? access = await _store.read(_accessKey);
    final String? refresh = await _store.read(_refreshKey);
    if (access == null || access.isEmpty) return null;
    if (refresh == null || refresh.isEmpty) return null;
    return AuthTokens(accessToken: access, refreshToken: refresh);
  }

  Future<void> _write(AuthTokens tokens) async {
    await _store.write(_accessKey, tokens.accessToken);
    await _store.write(_refreshKey, tokens.refreshToken);
  }

  Future<void> _delete() async {
    await _store.delete(_accessKey);
    await _store.delete(_refreshKey);
  }
}
