/// Custom scheme the backend redirects to once the identity provider is done.
/// Must stay in step with the intent filter in AndroidManifest.xml and the
/// server's MOBILE_DEEP_LINK_SCHEMES.
const String kAuthCallbackUri = 'par://auth/callback';

const String _scheme = 'par';
const String _host = 'auth';
const String _path = '/callback';

/// What a failed sign-in says when there is nothing more specific to say.
const String kSignInFailedMessage = 'Sign-in failed. Please try again.';

/// Result of the `par://auth/callback` deep link.
sealed class AuthCallback {
  const AuthCallback();

  /// The nonce the link answers, or null when it did not carry exactly one.
  /// A link without it cannot be matched to a sign-in, and so ends none.
  String? get state;
}

/// A one-time code, worth nothing without the verifier kept on the device.
class AuthCallbackSuccess extends AuthCallback {
  const AuthCallbackSuccess({required this.code, required this.state});

  final String code;

  @override
  final String state;
}

class AuthCallbackFailure extends AuthCallback {
  const AuthCallbackFailure(this.code, {this.state});

  final String code;

  @override
  final String? state;

  /// The server sends machine-readable codes, so the wording lives here rather
  /// than being parsed out of a response body.
  String get message => switch (code) {
        'not_authorized' =>
          'Your account is not authorized to use Pick-a-Recipe. Ask an '
              'administrator to add you to the right group in your identity '
              'provider.',
        'server_misconfigured' =>
          'Mobile sign-in is not configured on the server.',
        'token_exchange_failed' =>
          'Could not reach the identity provider. Please try again.',
        'invalid_request' || 'invalid_grant' =>
          'Sign-in did not complete. Please try again.',
        _ => kSignInFailedMessage,
      };
}

/// Parses an incoming deep link.
///
/// Returns null when [uri] is not the auth callback, so unrelated deep links
/// (shared recipe URLs, for instance) fall through to their own handlers.
AuthCallback? parseAuthCallback(Uri uri) {
  if (uri.scheme.toLowerCase() != _scheme) return null;
  if (uri.host.toLowerCase() != _host) return null;
  if (uri.path != _path) return null;

  // Only a server that predates PKCE puts anything in the fragment, and the
  // app never starts a sign-in with one.
  if (uri.hasFragment) return const AuthCallbackFailure('invalid_request');

  final Map<String, List<String>> params = uri.queryParametersAll;
  final String? state = _single(params['state']);
  final String? code = _single(params['code']);
  final String? error = _single(params['error']);
  final bool hasCode = params.containsKey('code');
  final bool hasError = params.containsKey('error');

  if (hasError && !hasCode && error != null) {
    return AuthCallbackFailure(error, state: state);
  }
  if (hasCode && !hasError && code != null && state != null) {
    return AuthCallbackSuccess(code: code, state: state);
  }
  return AuthCallbackFailure('invalid_request', state: state);
}

/// The value when there is exactly one and it is not empty.
String? _single(List<String>? values) {
  if (values == null || values.length != 1 || values.single.isEmpty) {
    return null;
  }
  return values.single;
}
