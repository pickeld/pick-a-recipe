import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';

/// A fresh PKCE code verifier (RFC 7636): 32 random bytes, which encode to
/// 43 characters, the shortest verifier the RFC allows.
String generatePkceVerifier() {
  final Random random = Random.secure();
  return _base64UrlNoPadding(
    List<int>.generate(32, (_) => random.nextInt(256)),
  );
}

/// The `S256` challenge the server stores for [verifier].
String s256Challenge(String verifier) =>
    _base64UrlNoPadding(sha256.convert(ascii.encode(verifier)).bytes);

String _base64UrlNoPadding(List<int> bytes) =>
    base64Url.encode(bytes).replaceAll('=', '');
