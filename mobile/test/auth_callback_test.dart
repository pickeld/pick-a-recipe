import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/features/auth/auth_callback.dart';

void main() {
  group('parseAuthCallback', () {
    AuthCallback? parse(String link) => parseAuthCallback(Uri.parse(link));

    test('extracts the code and state from the query', () {
      final AuthCallback? result =
          parse('par://auth/callback?code=c1&state=nonce-1');

      expect(result, isA<AuthCallbackSuccess>());
      final AuthCallbackSuccess success = result! as AuthCallbackSuccess;
      expect(success.code, 'c1');
      expect(success.state, 'nonce-1');
    });

    test('percent-encoded values survive the round trip', () {
      final AuthCallbackSuccess success =
          parse('par://auth/callback?code=a%2Bb%2Fc%3D&state=s%2Bt')!
              as AuthCallbackSuccess;

      expect(success.code, 'a+b/c=');
      expect(success.state, 's+t');
    });

    test('surfaces a server error code, with its state, as readable copy', () {
      final AuthCallbackFailure failure =
          parse('par://auth/callback?error=not_authorized&state=nonce-1')!
              as AuthCallbackFailure;

      expect(failure.code, 'not_authorized');
      expect(failure.state, 'nonce-1');
      expect(failure.message, contains('not authorized'));
    });

    test('unknown error codes still produce a usable message', () {
      final AuthCallbackFailure failure =
          parse('par://auth/callback?error=something_new&state=s')!
              as AuthCallbackFailure;

      expect(failure.message, kSignInFailedMessage);
      expect(failure.message, isNot(contains('something_new')));
    });

    test('a callback with neither code nor error is malformed', () {
      final AuthCallbackFailure failure =
          parse('par://auth/callback?state=s')! as AuthCallbackFailure;

      expect(failure.code, 'invalid_request');
      expect(failure.state, 's');
    });

    test('a code and an error together are ambiguous', () {
      final AuthCallbackFailure failure =
          parse('par://auth/callback?code=c&error=access_denied&state=s')!
              as AuthCallbackFailure;

      expect(failure.code, 'invalid_request');
      expect(failure.state, 's');
    });

    test('duplicate or empty fields are not guessed at', () {
      for (final String link in <String>[
        'par://auth/callback?code=c1&code=c2&state=s',
        'par://auth/callback?code=&state=s',
        'par://auth/callback?error=a&error=b&state=s',
      ]) {
        final AuthCallbackFailure failure = parse(link)! as AuthCallbackFailure;
        expect(failure.code, 'invalid_request', reason: link);
        expect(failure.state, 's', reason: link);
      }
    });

    test('without exactly one state the link matches no sign-in', () {
      for (final String link in <String>[
        'par://auth/callback?code=c',
        'par://auth/callback?code=c&state=',
        'par://auth/callback?code=c&state=s1&state=s2',
        'par://auth/callback?error=not_authorized',
      ]) {
        final AuthCallback result = parse(link)!;
        expect(result, isA<AuthCallbackFailure>(), reason: link);
        expect(result.state, isNull, reason: link);
      }
    });

    test('rejects anything in the fragment', () {
      // Tokens in the fragment are what a server without PKCE would send.
      for (final String link in <String>[
        'par://auth/callback#access_token=a&refresh_token=r',
        'par://auth/callback?code=c&state=s#x',
      ]) {
        final AuthCallback result = parse(link)!;
        expect(result, isA<AuthCallbackFailure>(), reason: link);
        expect(result.state, isNull, reason: link);
      }
    });

    test('returns null for deep links that are not the auth callback', () {
      // Must stay null so unrelated deep links reach their own handlers.
      expect(parse('par://recipes/42'), isNull);
      expect(parse('https://auth/callback?code=c&state=s'), isNull);
      expect(parse('par://auth/other?code=c&state=s'), isNull);
    });

    test('scheme and host matching is case-insensitive', () {
      // Android can hand back a normalised or upper-cased authority.
      expect(
        parse('PAR://AUTH/callback?code=c&state=s'),
        isA<AuthCallbackSuccess>(),
      );
    });

    test('the advertised callback constant is the one that parses', () {
      // Guards against the constant and the matcher drifting apart.
      expect(
        parse('$kAuthCallbackUri?code=c&state=s'),
        isA<AuthCallbackSuccess>(),
      );
    });
  });
}
