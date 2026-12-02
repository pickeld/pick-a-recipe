import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/token_store.dart';
import 'auth_callback.dart';
import 'auth_repository.dart';
import 'auth_state.dart';

/// Drives the sign-in handshake and owns the session state the router reads.
class AuthController extends Notifier<AuthState> {
  @override
  AuthState build() => const AuthState.checking();

  TokenStore get _tokens => ref.read(tokenStoreProvider);
  AuthRepository get _repository => ref.read(authRepositoryProvider);

  /// Called at startup, and again from the retry button: a stored token pair
  /// is only trusted after the backend confirms it, so a revoked account does
  /// not linger in the UI.
  ///
  /// Only a refusal drops the pair. When the server cannot be reached the pair
  /// is kept and the error shown, so a retry can still pick the session up.
  Future<void> restore() async {
    if (state.isBusy) return;
    if (state.status == AuthStatus.signedOut) {
      state = state.copyWith(isBusy: true);
    }
    if (await _tokens.read() == null) {
      state = const AuthState.signedOut();
      return;
    }
    final MobileIdentity? identity;
    try {
      identity = await _repository.me();
    } on AuthApiException catch (error) {
      state = AuthState.signedOut(errorMessage: error.message, canResume: true);
      return;
    }
    if (identity == null) {
      await _tokens.clear();
      state = const AuthState.signedOut();
      return;
    }
    state = AuthState(
      status: AuthStatus.signedIn,
      username: identity.username,
      isAdmin: identity.isAdmin,
    );
  }

  /// Signs in with an account held by the instance itself.
  ///
  /// Unlike the single sign-on path this completes in one call, with no browser and
  /// no deep link: the server hands back the token pair directly.
  Future<void> signInWithPassword({
    required String username,
    required String password,
  }) async {
    if (state.isBusy) return;
    state = state.copyWith(isBusy: true);

    final AuthTokens tokens;
    try {
      tokens = await _repository.signInWithPassword(
        username: username,
        password: password,
      );
    } on AuthApiException catch (error) {
      state = state.copyWith(isBusy: false, errorMessage: error.message);
      return;
    }
    await _adopt(tokens);
  }

  /// Opens the system browser at the identity provider. Control returns to the app through
  /// the deep link handled by [completeSignIn].
  Future<void> signIn() async {
    if (state.isBusy) return;
    state = state.copyWith(isBusy: true);

    try {
      final Uri url = await _repository.loginUrl(redirectUri: kAuthCallbackUri);
      // An external browser, not a webview: it carries any existing provider
      // session cookie and keeps app code away from the credential entry.
      final bool launched = await ref.read(urlLauncherProvider)(url);
      if (!launched) {
        state = state.copyWith(
          isBusy: false,
          errorMessage: 'No browser available to complete sign-in.',
        );
        return;
      }
      // isBusy stays true: the browser is now in front of the user and the
      // deep link is what resolves it.
    } on AuthApiException catch (error) {
      state = state.copyWith(isBusy: false, errorMessage: error.message);
    }
  }

  /// Handles the `par://auth/callback` deep link. Ignores links that are not
  /// ours so other deep links keep working.
  Future<void> completeSignIn(Uri uri) async {
    final AuthCallback? callback = parseAuthCallback(uri);
    if (callback == null) return;

    switch (callback) {
      case AuthCallbackFailure(:final String message):
        state = AuthState.signedOut(errorMessage: message);
      case AuthCallbackSuccess(:final AuthTokens tokens):
        await _adopt(tokens);
    }
  }

  /// Stores a pair from a fresh sign-in and confirms it. A pair kept from an
  /// earlier sign-in is ended on the server first, since nothing could reach
  /// it once it is overwritten.
  Future<void> _adopt(AuthTokens tokens) async {
    final AuthTokens? kept = await _tokens.read();
    if (kept != null && kept.refreshToken != tokens.refreshToken) {
      await _repository.logout(kept.refreshToken);
    }
    await _tokens.save(tokens);
    await _confirmNewSession(tokens);
  }

  /// Adopts a pair that was just stored, once the server vouches for it.
  /// Unlike [restore], any failure discards it: nothing was signed in yet.
  Future<void> _confirmNewSession(AuthTokens tokens) async {
    MobileIdentity? identity;
    String? problem;
    try {
      identity = await _repository.me();
    } on AuthApiException catch (error) {
      problem = error.message;
    }
    if (identity == null) {
      // Ends the server-side sign-in too. A refresh may already have rotated
      // the pair; the server still accepts the spent token for this.
      await _repository.logout(tokens.refreshToken);
      await _tokens.clear();
      state = AuthState.signedOut(
        errorMessage: problem ??
            'Signed in, but the server rejected the session. '
                'Please try again.',
      );
      return;
    }
    state = AuthState(
      status: AuthStatus.signedIn,
      username: identity.username,
      isAdmin: identity.isAdmin,
    );
  }

  /// Signs out, telling the server first when [revoke] is set.
  ///
  /// The interceptor passes `revoke: false`: by then the server has already
  /// refused the session, and there is nothing left to end.
  Future<void> signOut({bool revoke = true}) async {
    if (revoke) {
      final AuthTokens? tokens = await _tokens.read();
      if (tokens != null) await _repository.logout(tokens.refreshToken);
    }
    await _tokens.clear();
    state = const AuthState.signedOut();
  }

  void dismissError() {
    if (state.errorMessage == null) return;
    state = state.copyWith();
  }
}

final NotifierProvider<AuthController, AuthState> authControllerProvider =
    NotifierProvider<AuthController, AuthState>(AuthController.new);
