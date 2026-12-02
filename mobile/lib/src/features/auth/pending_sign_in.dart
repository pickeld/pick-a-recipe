import 'dart:convert';

import '../../core/token_store.dart';

/// How long a browser sign-in may take before its callback is refused.
const Duration kPendingSignInLifetime = Duration(minutes: 10);

/// A browser sign-in that has been started and not yet completed.
///
/// The verifier is the half of PKCE that never leaves the device: whoever
/// receives the callback cannot exchange its code without it.
class PendingSignIn {
  const PendingSignIn({
    required this.verifier,
    required this.state,
    required this.server,
    required this.createdAt,
  });

  final String verifier;

  /// The server's nonce, echoed back on the callback.
  final String state;

  /// The base URL the challenge was registered with.
  final String server;
  final DateTime createdAt;

  /// Also true for a record from the future, so a clock set back cannot keep
  /// one alive.
  bool isExpiredAt(DateTime now) {
    final Duration age = now.difference(createdAt);
    return age.isNegative || age > kPendingSignInLifetime;
  }
}

/// Keeps the pending sign-in across a process death: Android may kill the app
/// while the browser is in front, and the callback then cold-starts it.
///
/// One record, written whole, so a verifier is never stored without the state
/// and server it belongs to.
class PendingSignInStore {
  const PendingSignInStore(this._store);

  static const String _key = 'auth.pending_sign_in';

  final SecureKeyValueStore _store;

  /// Null when there is none, or when what is stored cannot be read.
  Future<PendingSignIn?> read() async {
    final String? raw = await _store.read(_key);
    if (raw == null) return null;
    final Object? json;
    try {
      json = jsonDecode(raw);
    } on FormatException {
      return null;
    }
    if (json
        case {
          'verifier': final String verifier,
          'state': final String state,
          'server': final String server,
          'created_at': final int createdAt,
        }) {
      return PendingSignIn(
        verifier: verifier,
        state: state,
        server: server,
        createdAt: DateTime.fromMillisecondsSinceEpoch(createdAt, isUtc: true),
      );
    }
    return null;
  }

  Future<void> save(PendingSignIn pending) => _store.write(
        _key,
        jsonEncode(<String, Object>{
          'verifier': pending.verifier,
          'state': pending.state,
          'server': pending.server,
          'created_at': pending.createdAt.millisecondsSinceEpoch,
        }),
      );

  Future<void> clear() => _store.delete(_key);
}
