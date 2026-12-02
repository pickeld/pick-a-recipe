import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/features/auth/pkce.dart';

void main() {
  test('a verifier is 43 unpadded base64url characters, fresh each time', () {
    final String verifier = generatePkceVerifier();

    expect(verifier, matches(RegExp(r'^[A-Za-z0-9_-]{43}$')));
    expect(generatePkceVerifier(), isNot(verifier));
  });

  test('the challenge matches RFC 7636 appendix B', () {
    expect(
      s256Challenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'),
      'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
    );
  });
}
