import 'dart:async';

import 'package:dio/dio.dart';

import 'token_store.dart';

/// Backend paths for the mobile auth handshake.
const String kRefreshPath = '/api/mobile/auth/refresh';
const String kLoginUrlPath = '/api/mobile/auth/login-url';
const String kPasswordLoginPath = '/api/mobile/auth/login';
const String kLogoutPath = '/api/mobile/auth/logout';
const String kTokenPath = '/api/mobile/auth/token';
const String kMobileMePath = '/api/mobile/me';

/// Paths that carry the refresh token in their body: no bearer header, and a
/// 401 from them is an answer, not a cue to refresh.
const Set<String> _refreshTokenPaths = <String>{kRefreshPath, kLogoutPath};

/// Sent without a bearer header. The code exchange proves itself with the
/// PKCE verifier; a kept pair's access token has no business beside it.
const Set<String> _noBearerPaths = <String>{..._refreshTokenPaths, kTokenPath};

/// A 401 from these is the server's answer, never a cue to refresh: a wrong
/// password must not spend (or rotate) a pair the user still holds, and a
/// one-time code must not be sent twice.
const Set<String> _noRefreshOn401 = <String>{
  ..._refreshTokenPaths,
  kPasswordLoginPath,
  kTokenPath,
};

/// True when the server refused the credential itself, as opposed to failing
/// to answer. Only this ends a session; anything else keeps the pair.
bool isCredentialRejection(DioException error) {
  final int? status = error.response?.statusCode;
  return status == 400 || status == 401;
}

/// How one refresh attempt ended, shared by every request that waited on it.
class _RefreshOutcome {
  const _RefreshOutcome.renewed(this.session, AuthTokens this.tokens)
      : error = null,
        signedOut = false;
  const _RefreshOutcome.signedOut(this.session)
      : tokens = null,
        error = null,
        signedOut = true;
  const _RefreshOutcome.failed(this.session, DioException this.error)
      : tokens = null,
        signedOut = false;
  const _RefreshOutcome.superseded()
      : session = null,
        tokens = null,
        error = null,
        signedOut = false;

  /// The sign-in the refresh ran for, from [TokenStore.readSession]. Null when
  /// the stored pair changed under it, so nothing may be replayed.
  final int? session;
  final AuthTokens? tokens;

  /// Forwarded instead of the original 401, so a caller can tell an
  /// unreachable server from a rejected session.
  final DioException? error;
  final bool signedOut;
}

/// Fails a request whose sign-in ended while it waited on a refresh. Not a
/// 401: callers take that as the current session being refused, and would
/// clear a pair that belongs to someone else.
DioException _sessionChanged(RequestOptions request) =>
    DioException.requestCancelled(
      requestOptions: request,
      reason: 'The sign-in this request was made under has ended.',
    );

/// Unauthenticated: how a server describes the way in, before there is any
/// session to describe it with.
const String kAuthStatusPath = '/api/auth/status';

/// Attaches the bearer token to outgoing requests and renews it once when the
/// backend rejects it, so a 15-minute access token expiring mid-session is
/// invisible to the user.
class AuthInterceptor extends Interceptor {
  AuthInterceptor({
    required this._dio,
    required this._tokenStore,
    required this._onSignedOut,
  });

  static const String _retriedFlag = 'auth.retried';

  /// The [TokenStore] session a request went out under. A request is only
  /// ever refreshed and replayed within that session.
  static const String _sessionKey = 'auth.session';

  final Dio _dio;
  final TokenStore _tokenStore;
  final Future<void> Function() _onSignedOut;

  /// Shared across callers so a burst of parallel 401s spends one refresh
  /// token instead of racing several and invalidating each other.
  Future<_RefreshOutcome>? _inFlightRefresh;

  @override
  Future<void> onRequest(
    RequestOptions options,
    RequestInterceptorHandler handler,
  ) async {
    // These authenticate with what is in their body; an expired access token
    // in the header would only muddy the result.
    if (!_noBearerPaths.contains(options.path)) {
      final (:AuthTokens? tokens, :int session) =
          await _tokenStore.readSession();
      final Object? pinned = options.extra[_sessionKey];
      if (pinned is int && pinned != session) {
        // A replay whose sign-in ended between the refresh and now.
        return handler.reject(_sessionChanged(options));
      }
      options.extra[_sessionKey] = session;
      if (tokens != null) {
        options.headers['Authorization'] = 'Bearer ${tokens.accessToken}';
      }
    }
    handler.next(options);
  }

  @override
  Future<void> onError(
    DioException err,
    ErrorInterceptorHandler handler,
  ) async {
    final RequestOptions request = err.requestOptions;
    final bool retryable = err.response?.statusCode == 401 &&
        !_noRefreshOn401.contains(request.path) &&
        request.extra[_retriedFlag] != true;
    if (!retryable) {
      return handler.next(err);
    }

    final int? session = request.extra[_sessionKey] as int?;
    final _RefreshOutcome outcome = await _refresh(session);
    if (session == null || outcome.session != session) {
      return handler.next(_sessionChanged(request));
    }
    if (outcome.tokens == null) {
      if (outcome.signedOut) await _onSignedOut();
      return handler.next(outcome.error ?? err);
    }

    request.extra[_retriedFlag] = true;
    try {
      // In Dio 5, fetch runs onRequest again: the header is re-read from the
      // store there, and the replay is refused if its session has ended.
      handler.resolve(await _dio.fetch<dynamic>(request));
    } on DioException catch (retryError) {
      handler.next(retryError);
    }
  }

  /// A request that joins a refresh begun under another session gets that
  /// refresh's session back, and is failed by the caller.
  Future<_RefreshOutcome> _refresh(int? session) {
    return _inFlightRefresh ??= _performRefresh(session).whenComplete(() {
      _inFlightRefresh = null;
    });
  }

  Future<_RefreshOutcome> _performRefresh(int? expected) async {
    final (tokens: AuthTokens? current, :int session) =
        await _tokenStore.readSession();
    // Another sign-in, or another server, since the request went out: its
    // refresh token is not this request's to spend.
    if (session != expected) return const _RefreshOutcome.superseded();
    if (current == null) return _RefreshOutcome.signedOut(session);

    final Response<Object?> response;
    try {
      response = await _dio.post<Object?>(
        kRefreshPath,
        data: <String, String>{'refresh_token': current.refreshToken},
      );
    } on DioException catch (error) {
      if (!isCredentialRejection(error)) {
        // Timeouts and server errors keep the pair. If the server did rotate
        // before the answer was lost, the same token gets the same new pair
        // back within its grace window.
        return _RefreshOutcome.failed(session, error);
      }
      // Rejected outright: drop the pair, unless a sign-out or another
      // sign-in has replaced it while this was in flight.
      if (await _tokenStore.clearIf(current)) {
        return _RefreshOutcome.signedOut(session);
      }
      return const _RefreshOutcome.superseded();
    }

    final Object? body = response.data;
    final Object? access = body is Map ? body['access_token'] : null;
    final Object? refresh = body is Map ? body['refresh_token'] : null;
    if (access is! String || refresh is! String) {
      return _RefreshOutcome.failed(
        session,
        DioException.badResponse(
          statusCode: response.statusCode ?? 200,
          requestOptions: response.requestOptions,
          response: response,
        ),
      );
    }
    final AuthTokens tokens =
        AuthTokens(accessToken: access, refreshToken: refresh);
    // Persisted before any request is replayed, so a crash after the replay
    // cannot leave the device holding the token that was just spent.
    if (await _tokenStore.replace(current, tokens)) {
      return _RefreshOutcome.renewed(session, tokens);
    }
    // The stored pair changed while the refresh was in flight. Whatever is
    // there now belongs to another sign-in: never replay with it, and never
    // write back over it.
    return const _RefreshOutcome.superseded();
  }
}

Dio createApiClient({
  required String baseUrl,
  required TokenStore tokenStore,
  required Future<void> Function() onSignedOut,
  HttpClientAdapter? adapter,
}) {
  final Dio dio = Dio(
    BaseOptions(
      baseUrl: baseUrl,
      connectTimeout: const Duration(seconds: 15),
      receiveTimeout: const Duration(seconds: 30),
    ),
  );
  if (adapter != null) {
    dio.httpClientAdapter = adapter;
  }
  dio.interceptors.add(
    AuthInterceptor(
      dio: dio,
      tokenStore: tokenStore,
      onSignedOut: onSignedOut,
    ),
  );
  return dio;
}
