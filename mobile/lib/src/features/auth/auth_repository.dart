import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import '../../core/token_store.dart';
import 'auth_callback.dart';

/// How long a sign-out waits on the server before clearing the device anyway.
const Duration kLogoutDeadline = Duration(seconds: 5);

/// The platform as the server records it for a sign-in.
String clientPlatform() => switch (defaultTargetPlatform) {
      TargetPlatform.android => 'android',
      TargetPlatform.iOS => 'ios',
      _ => 'other',
    };

class MobileIdentity {
  const MobileIdentity({required this.username, required this.isAdmin});

  final String username;
  final bool isAdmin;
}

/// How a given server expects to be signed into, from `/api/auth/status`.
///
/// Read before any credential is asked for, so the app offers the one way in
/// that instance actually has instead of a guess the server will refuse.
class ServerAuthStatus {
  const ServerAuthStatus({
    required this.localAuthEnabled,
    required this.ssoEnabled,
    required this.setupRequired,
    required this.mobileAuthEnabled,
    this.ssoProviderName = 'SSO',
  });

  factory ServerAuthStatus.fromJson(Map<String, dynamic> json) {
    final String providerName =
        (json['sso_provider_name'] as String? ?? '').trim();
    return ServerAuthStatus(
      localAuthEnabled: json['local_auth_enabled'] as bool? ?? false,
      ssoEnabled: json['sso_enabled'] as bool? ?? false,
      setupRequired: json['setup_required'] as bool? ?? false,
      mobileAuthEnabled: json['mobile_auth_enabled'] as bool? ?? false,
      // Servers older than the OIDC rename do not send it; 'SSO' reads
      // correctly whichever provider is behind it.
      ssoProviderName: providerName.isEmpty ? 'SSO' : providerName,
    );
  }

  /// Username and password accounts held by the instance itself.
  final bool localAuthEnabled;

  /// An OpenID Connect provider, reached through the system browser.
  final bool ssoEnabled;

  /// What this server calls its identity provider, for the sign-in button.
  final String ssoProviderName;

  /// No account exists yet; nobody can sign in until one is made in a browser.
  final bool setupRequired;

  /// JWT_SECRET_KEY is set, without which no app sign-in works at all.
  final bool mobileAuthEnabled;
}

/// Thrown when the backend refuses a request for a reason worth showing.
class AuthApiException implements Exception {
  const AuthApiException(this.message);

  final String message;

  @override
  String toString() => message;
}

/// Wraps the three `/api/mobile/*` endpoints.
class AuthRepository {
  const AuthRepository(this._dio);

  final Dio _dio;

  /// The base URL this repository talks to.
  String get server => _dio.options.baseUrl;

  /// Asks the backend for an OIDC authorization URL bound to a single-use
  /// nonce, which comes back as [state], and to [codeChallenge]. The nonce is
  /// minted and validated server-side, so the app never handles the OIDC
  /// client secret.
  Future<({Uri url, String state})> loginUrl({
    required String redirectUri,
    required String codeChallenge,
  }) async {
    try {
      final Response<Map<String, dynamic>> response =
          await _dio.get<Map<String, dynamic>>(
        kLoginUrlPath,
        queryParameters: <String, String>{
          'redirect': redirectUri,
          'code_challenge': codeChallenge,
          'code_challenge_method': 'S256',
        },
      );
      // A server that did not store the challenge would end the sign-in by
      // putting tokens in the redirect itself, where any app holding the
      // scheme could read them. Such a sign-in is not started, and the user
      // is pointed at the server rather than asked to try again.
      if (response.data?['code_challenge_method'] != 'S256') {
        throw AuthApiException(
          const AuthCallbackFailure('server_misconfigured').message,
        );
      }
      final String? url = response.data?['auth_url'] as String?;
      final String? state = response.data?['state'] as String?;
      if (url == null || url.isEmpty || state == null || state.isEmpty) {
        throw const AuthApiException(
          'The server did not return a sign-in URL.',
        );
      }
      return (url: Uri.parse(url), state: state);
    } on DioException catch (error) {
      throw AuthApiException(_describe(error));
    }
  }

  /// Trades the one-time code from the callback for a token pair.
  ///
  /// Sent once: the code is single use, so a timeout is the end of it and the
  /// user starts again. Redirects are not followed, so the verifier is only
  /// ever posted to the server that holds the challenge.
  Future<AuthTokens> exchangeCode({
    required String code,
    required String verifier,
  }) async {
    try {
      final Response<Map<String, dynamic>> response =
          await _dio.post<Map<String, dynamic>>(
        kTokenPath,
        data: <String, String>{
          'code': code,
          'code_verifier': verifier,
          'device_label': 'Pick-a-Recipe',
          'platform': clientPlatform(),
        },
        options: Options(followRedirects: false),
      );
      return _tokensFrom(response);
    } on DioException catch (error) {
      // Every refused grant is the same 400: expired, spent, or a wrong
      // verifier. The server's code is not shown as it is.
      if (error.response?.statusCode == 400) {
        throw AuthApiException(
          const AuthCallbackFailure('invalid_grant').message,
        );
      }
      throw AuthApiException(_describe(error));
    }
  }

  /// Exchanges a local username and password for a token pair.
  ///
  /// Only servers running `AUTH_MODE=local` accept this; the caller decides
  /// whether to offer it by reading [ServerAuthStatus] first.
  Future<AuthTokens> signInWithPassword({
    required String username,
    required String password,
  }) async {
    try {
      final Response<Map<String, dynamic>> response =
          await _dio.post<Map<String, dynamic>>(
        kPasswordLoginPath,
        data: <String, String>{
          'username': username,
          'password': password,
          // Names the sign-in in the server's device list.
          'device_label': 'Pick-a-Recipe',
          'platform': clientPlatform(),
        },
      );
      return _tokensFrom(response);
    } on DioException catch (error) {
      throw AuthApiException(_describe(error));
    }
  }

  /// Who the stored session belongs to, or null once the server has refused
  /// it. Throws [AuthApiException] when the server could not say, so a
  /// timeout or an outage does not cost the user their session.
  Future<MobileIdentity?> me() async {
    try {
      final Response<Map<String, dynamic>> response =
          await _dio.get<Map<String, dynamic>>(kMobileMePath);
      final String? username = response.data?['username'] as String?;
      if (username == null) {
        throw const AuthApiException(
          'The server did not return a session. Please try again.',
        );
      }
      return MobileIdentity(
        username: username,
        isAdmin: response.data?['is_admin'] as bool? ?? false,
      );
    } on DioException catch (error) {
      // A 401 here is one the interceptor could not rescue with a refresh.
      if (isCredentialRejection(error)) return null;
      throw AuthApiException(_describe(error));
    }
  }

  /// Ends this device's sign-in on the server. Best effort: it gives up
  /// quickly and never throws, since the caller clears the device either way.
  Future<void> logout(String refreshToken) async {
    final CancelToken cancel = CancelToken();
    final Timer deadline = Timer(kLogoutDeadline, cancel.cancel);
    try {
      await _dio.post<void>(
        kLogoutPath,
        data: <String, String>{'refresh_token': refreshToken},
        cancelToken: cancel,
      );
    } on DioException {
      // Offline or refused: the server-side sign-in then expires on its own.
    } finally {
      deadline.cancel();
    }
  }

  AuthTokens _tokensFrom(Response<Map<String, dynamic>> response) {
    final String? access = response.data?['access_token'] as String?;
    final String? refresh = response.data?['refresh_token'] as String?;
    if (access == null || refresh == null) {
      throw const AuthApiException(
        'The server did not return a session. Please try again.',
      );
    }
    return AuthTokens(accessToken: access, refreshToken: refresh);
  }

  String _describe(DioException error) {
    final int? status = error.response?.statusCode;
    if (status == 503) {
      return 'Mobile sign-in is not enabled on this server.';
    }
    final Object? data = error.response?.data;
    if (data is Map && data['error'] is String) {
      return data['error'] as String;
    }
    if (status != null) {
      return 'The server rejected the sign-in request ($status).';
    }
    return 'Could not reach ${_dio.options.baseUrl}. Check your connection.';
  }
}
