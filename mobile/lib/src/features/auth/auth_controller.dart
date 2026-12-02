import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/token_store.dart';
import 'auth_callback.dart';
import 'auth_repository.dart';
import 'auth_state.dart';
import 'pending_sign_in.dart';
import 'pkce.dart';

/// What an incoming deep link did to the pending sign-in.
enum CallbackOutcome {
  /// Not the answer to a pending sign-in. Nothing changed.
  ignored,

  /// Ended the pending sign-in without storing a pair.
  ended,

  /// Stored a new pair, whether or not the server then vouched for it.
  adopted,
}

/// Drives the sign-in handshake and owns the session state the router reads.
class AuthController extends Notifier<AuthState> {
  @override
  AuthState build() => const AuthState.checking();

  TokenStore get _tokens => ref.read(tokenStoreProvider);
  PendingSignInStore get _pending => ref.read(pendingSignInStoreProvider);
  AuthRepository get _repository => ref.read(authRepositoryProvider);

  /// Bumped by every sign-in and sign-out. Work that finds it changed belongs
  /// to a sign-in that has since ended, and must not touch state or storage.
  int _attempt = 0;

  /// Reads and writes of the pending sign-in run one at a time, so a callback
  /// delivered twice (initial link and stream) is claimed only once.
  Future<void> _pendingTail = Future<void>.value();

  Future<T> _serialPending<T>(Future<T> Function() operation) {
    final Future<T> result = _pendingTail.then((_) => operation());
    _pendingTail = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  /// Takes the pending sign-in [callback] answers, removing it so it cannot
  /// be answered twice. Anything else leaves a live sign-in where it is.
  ///
  /// Gives up when a sign-in or sign-out has happened since [attempt] was
  /// noted, so one that lands during the storage round trip wins.
  Future<PendingSignIn?> _claim(
    AuthCallback callback,
    AuthRepository repository,
    int attempt,
  ) =>
      _serialPending(() async {
        final PendingSignIn? pending = await _pending.read();
        if (pending == null || attempt != _attempt) return null;
        if (pending.isExpiredAt(ref.read(clockProvider)())) {
          await _pending.clear();
          return null;
        }
        if (callback.state != pending.state) return null;
        // The code can only be redeemed where its challenge was registered.
        if (pending.server != repository.server) return null;
        await _pending.clear();
        if (attempt != _attempt) return null;
        return pending;
      });

  Future<void> _dropPendingIf(bool Function(PendingSignIn pending) test) =>
      _serialPending(() async {
        final PendingSignIn? pending = await _pending.read();
        if (pending != null && test(pending)) await _pending.clear();
      });

  /// Called at startup, and again from the retry button: a stored token pair
  /// is only trusted after the backend confirms it, so a revoked account does
  /// not linger in the UI.
  ///
  /// Only a refusal drops the pair. When the server cannot be reached the pair
  /// is kept and the error shown, so a retry can still pick the session up.
  ///
  /// With no pair stored there is nothing to check, and a message already
  /// showing (a sign-in that just failed) stays.
  Future<void> restore() async {
    if (state.isBusy) return;
    final String? shown = state.errorMessage;
    if (state.status == AuthStatus.signedOut) {
      state = state.copyWith(isBusy: true);
    }
    final int attempt = _attempt;
    await _dropPendingIf(
      (PendingSignIn p) => p.isExpiredAt(ref.read(clockProvider)()),
    );
    if (await _tokens.read() == null) {
      if (attempt == _attempt) state = AuthState.signedOut(errorMessage: shown);
      return;
    }
    final MobileIdentity? identity;
    try {
      identity = await _repository.me();
    } on AuthApiException catch (error) {
      if (attempt != _attempt) return;
      state = AuthState.signedOut(errorMessage: error.message, canResume: true);
      return;
    }
    // A sign-in completed meanwhile; this answer is about the pair it replaced.
    if (attempt != _attempt) return;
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
    final int attempt = ++_attempt;
    final AuthRepository repository = _repository;

    final AuthTokens tokens;
    try {
      tokens = await repository.signInWithPassword(
        username: username,
        password: password,
      );
    } on AuthApiException catch (error) {
      if (attempt != _attempt) return;
      state = state.copyWith(isBusy: false, errorMessage: error.message);
      return;
    }
    await _adopt(tokens, attempt, repository);
  }

  /// Opens the system browser at the identity provider. Control returns to the app through
  /// the deep link handled by [completeSignIn].
  Future<void> signIn() async {
    if (state.isBusy) return;
    state = state.copyWith(isBusy: true);
    final int attempt = ++_attempt;

    final String verifier = generatePkceVerifier();
    final AuthRepository repository = _repository;
    try {
      final (:Uri url, state: String nonce) = await repository.loginUrl(
        redirectUri: kAuthCallbackUri,
        codeChallenge: s256Challenge(verifier),
      );
      // Saved before the browser opens: the app may not be alive when the
      // callback arrives.
      final bool saved = await _serialPending(() async {
        if (attempt != _attempt) return false;
        await _pending.save(
          PendingSignIn(
            verifier: verifier,
            state: nonce,
            server: repository.server,
            createdAt: ref.read(clockProvider)().toUtc(),
          ),
        );
        return true;
      });
      if (!saved) return;
      // An external browser, not a webview: it carries any existing provider
      // session cookie and keeps app code away from the credential entry.
      final bool launched = await ref.read(urlLauncherProvider)(url);
      if (!launched) {
        await _dropPendingIf((PendingSignIn p) => p.state == nonce);
        if (attempt != _attempt) return;
        state = state.copyWith(
          isBusy: false,
          errorMessage: 'No browser available to complete sign-in.',
        );
        return;
      }
      // isBusy stays true: the browser is now in front of the user and the
      // deep link is what resolves it.
    } on AuthApiException catch (error) {
      if (attempt != _attempt) return;
      state = state.copyWith(isBusy: false, errorMessage: error.message);
    }
  }

  /// Handles the `par://auth/callback` deep link, and returns whether it
  /// answered the pending sign-in. Ignores links that are not ours so other
  /// deep links keep working, and callbacks for any other sign-in, so a stray
  /// or forged one cannot end the real one.
  Future<bool> completeSignIn(Uri uri) async =>
      await answerCallback(uri) != CallbackOutcome.ignored;

  /// [completeSignIn], saying also whether a new pair was stored. Startup
  /// uses it to decide whether the stored session still needs checking.
  Future<CallbackOutcome> answerCallback(Uri uri) async {
    final AuthCallback? callback = parseAuthCallback(uri);
    if (callback == null) return CallbackOutcome.ignored;
    // One client throughout: the code goes to the server that was checked.
    final AuthRepository repository = _repository;
    final PendingSignIn? pending =
        await _claim(callback, repository, _attempt);
    if (pending == null) return CallbackOutcome.ignored;
    final int attempt = ++_attempt;

    switch (callback) {
      case AuthCallbackFailure(:final String message):
        state = AuthState.signedOut(
          errorMessage: message,
          canResume: state.canResume,
        );
      case AuthCallbackSuccess(:final String code):
        final AuthTokens tokens;
        try {
          tokens = await repository.exchangeCode(
            code: code,
            verifier: pending.verifier,
          );
        } on AuthApiException catch (error) {
          if (attempt != _attempt) return CallbackOutcome.ended;
          // A kept pair stays: this sign-in never replaced it.
          state = AuthState.signedOut(
            errorMessage: error.message,
            canResume: state.canResume,
          );
          return CallbackOutcome.ended;
        }
        if (await _adopt(tokens, attempt, repository)) {
          return CallbackOutcome.adopted;
        }
    }
    return CallbackOutcome.ended;
  }

  /// Stores a pair from a fresh sign-in and confirms it, and returns whether
  /// it was stored. A pair kept from an earlier sign-in is ended on the
  /// server first, since nothing could reach it once it is overwritten.
  ///
  /// A pair that arrives after a sign-out or a server switch is not stored.
  /// It is ended on the server that issued it when that is still the one in
  /// use; after a switch it runs out on its own.
  Future<bool> _adopt(
    AuthTokens tokens,
    int attempt,
    AuthRepository repository,
  ) async {
    if (attempt == _attempt) {
      final AuthTokens? kept = await _tokens.read();
      if (kept != null && kept.refreshToken != tokens.refreshToken) {
        await repository.logout(kept.refreshToken);
      }
    }
    // Checked right before the save, which queues at once: a sign-out after
    // this point clears what it writes.
    if (attempt != _attempt) {
      if (identical(repository, _repository)) {
        await repository.logout(tokens.refreshToken);
      }
      return false;
    }
    await _tokens.save(tokens);
    await _confirmNewSession(tokens, attempt, repository);
    return true;
  }

  /// Adopts a pair that was just stored, once the server vouches for it.
  /// Unlike [restore], any failure discards it: nothing was signed in yet.
  Future<void> _confirmNewSession(
    AuthTokens tokens,
    int attempt,
    AuthRepository repository,
  ) async {
    MobileIdentity? identity;
    String? problem;
    try {
      identity = await repository.me();
    } on AuthApiException catch (error) {
      problem = error.message;
    }
    // Signed out meanwhile, and the pair cleared with it.
    if (identity != null && attempt != _attempt) return;
    if (identity == null) {
      // Ends the server-side sign-in too. A refresh may already have rotated
      // the pair; the server still accepts the spent token for this.
      if (attempt != _attempt) {
        // Ended meanwhile: what is stored now, and the state, belong to
        // whatever ended it.
        if (identical(repository, _repository)) {
          await repository.logout(tokens.refreshToken);
        }
        return;
      }
      await repository.logout(tokens.refreshToken);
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
  ///
  /// Also ends a browser sign-in in progress, so its callback is refused and
  /// a result already on its way is dropped.
  Future<void> signOut({bool revoke = true}) async {
    _attempt++;
    await _serialPending(_pending.clear);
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
