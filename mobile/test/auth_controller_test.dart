import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/core/api_client.dart';
import 'package:pickarecipe/src/core/providers.dart';
import 'package:pickarecipe/src/core/token_store.dart';
import 'package:pickarecipe/src/features/auth/auth_callback.dart';
import 'package:pickarecipe/src/features/auth/auth_controller.dart';
import 'package:pickarecipe/src/features/auth/auth_repository.dart';
import 'package:pickarecipe/src/features/auth/auth_state.dart';
import 'package:pickarecipe/src/features/auth/pending_sign_in.dart';
import 'package:pickarecipe/src/features/auth/pkce.dart';

import 'support/fakes.dart';

void main() {
  late FakeSecureStore secureStore;
  late List<Uri> launched;
  late List<PendingSignIn?> pendingAtLaunch;
  late String serverUrl;
  late DateTime now;

  setUp(() {
    secureStore = FakeSecureStore();
    launched = <Uri>[];
    pendingAtLaunch = <PendingSignIn?>[];
    serverUrl = 'https://recipes.example.com';
    now = DateTime.utc(2026, 12, 2, 12);
  });

  Future<PendingSignIn?> pending() => PendingSignInStore(secureStore).read();

  /// Builds a container wired to a fake transport and a recording launcher.
  ProviderContainer harnessWith(
    FakeAdapter adapter, {
    bool launchSucceeds = true,
  }) {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        secureStoreProvider.overrideWithValue(secureStore),
        clockProvider.overrideWithValue(() => now),
        urlLauncherProvider.overrideWithValue((Uri url) async {
          launched.add(url);
          pendingAtLaunch.add(await pending());
          return launchSucceeds;
        }),
        dioProvider.overrideWith(
          (Ref ref) => createApiClient(
            baseUrl: serverUrl,
            tokenStore: ref.watch(tokenStoreProvider),
            onSignedOut: () async => ref
                .read(authControllerProvider.notifier)
                .signOut(revoke: false),
            adapter: adapter,
          ),
        ),
      ],
    );
    addTearDown(container.dispose);
    return container;
  }

  ProviderContainer harness(
    Map<String, List<FakeReply>> replies, {
    bool launchSucceeds = true,
  }) {
    return harnessWith(FakeAdapter(replies), launchSucceeds: launchSucceeds);
  }

  AuthController controllerOf(ProviderContainer c) =>
      c.read(authControllerProvider.notifier);
  AuthState stateOf(ProviderContainer c) => c.read(authControllerProvider);

  Future<void> seed(ProviderContainer c) => c.read(tokenStoreProvider).save(
        const AuthTokens(accessToken: 'access-1', refreshToken: 'refresh-1'),
      );

  List<Object?> logoutsSent(FakeAdapter adapter) => adapter.requests
      .where((RequestOptions r) => r.path == kLogoutPath)
      .map((RequestOptions r) => r.data)
      .toList();

  const Map<String, dynamic> freshPair = <String, dynamic>{
    'access_token': 'a1',
    'refresh_token': 'r1',
  };

  Future<void> signInAsAda(ProviderContainer c) =>
      controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'correct horse battery',
      );

  const Map<String, dynamic> loginUrlReply = <String, dynamic>{
    'auth_url': 'https://id.example.com/authorize?state=nonce-1',
    'state': 'nonce-1',
    'code_challenge_method': 'S256',
  };

  const List<FakeReply> meAda = <FakeReply>[
    FakeReply(200, <String, dynamic>{'username': 'ada'}),
  ];

  /// Replies for a browser sign-in, plus whatever the test needs after it.
  Map<String, List<FakeReply>> sso([
    Map<String, List<FakeReply>> rest = const <String, List<FakeReply>>{},
  ]) =>
      <String, List<FakeReply>>{
        kLoginUrlPath: <FakeReply>[const FakeReply(200, loginUrlReply)],
        ...rest,
      };

  Uri callback({String query = 'code=c1&state=nonce-1'}) =>
      Uri.parse('$kAuthCallbackUri?$query');

  /// Lets a held request reach the adapter.
  Future<void> untilSent(FakeAdapter adapter, String path) async {
    while (adapter.callsTo(path) == 0) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  group('signIn', () {
    test('saves the attempt, then launches the URL the backend hands back',
        () async {
      final ProviderContainer c = harness(sso());

      await controllerOf(c).signIn();

      expect(launched.single.toString(),
          'https://id.example.com/authorize?state=nonce-1');
      final PendingSignIn saved = pendingAtLaunch.single!;
      expect(saved.state, 'nonce-1');
      expect(saved.server, 'https://recipes.example.com');
      expect(saved.createdAt, now);
      // Stays busy: the browser is in front of the user until the deep link.
      expect(stateOf(c).isBusy, isTrue);
      expect(stateOf(c).errorMessage, isNull);
    });

    test('sends the challenge for the verifier it keeps', () async {
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);

      await controllerOf(c).signIn();

      final PendingSignIn saved = (await pending())!;
      expect(adapter.requests.single.queryParameters, <String, dynamic>{
        'redirect': 'par://auth/callback',
        'code_challenge': s256Challenge(saved.verifier),
        'code_challenge_method': 'S256',
      });
      expect(kAuthCallbackUri, 'par://auth/callback');
    });

    test('opens no browser for a server that did not take the challenge',
        () async {
      // Such a server would put the tokens themselves in the redirect.
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kLoginUrlPath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'auth_url': 'https://id.example.com/authorize',
            'state': 'nonce-1',
          }),
        ],
      });

      await controllerOf(c).signIn();

      expect(launched, isEmpty);
      expect(stateOf(c).isBusy, isFalse);
      // Points at the server: trying again would get the same answer.
      expect(stateOf(c).errorMessage,
          'Mobile sign-in is not configured on the server.');
      expect(await pending(), isNull);
    });

    test('explains a server without mobile auth enabled', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kLoginUrlPath: <FakeReply>[const FakeReply(503)],
      });

      await controllerOf(c).signIn();

      expect(stateOf(c).isBusy, isFalse);
      expect(stateOf(c).errorMessage, contains('not enabled'));
      expect(launched, isEmpty);
      expect(await pending(), isNull);
    });

    test('reports when no browser could be opened, and drops the attempt',
        () async {
      final ProviderContainer c = harness(sso(), launchSucceeds: false);

      await controllerOf(c).signIn();

      expect(stateOf(c).isBusy, isFalse);
      expect(stateOf(c).errorMessage, contains('No browser'));
      expect(await pending(), isNull);
    });

    test('a second tap while busy does not burn another nonce', () async {
      final ProviderContainer c = harness(sso());

      await controllerOf(c).signIn();
      await controllerOf(c).signIn();

      expect(launched, hasLength(1));
    });
  });

  group('signInWithPassword', () {
    test('stores the pair the server returns and adopts the identity',
        () async {
      // No browser and no deep link on this path: the server hands the tokens
      // straight back, so sign-in completes in one call.
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'access_token': 'a1',
            'refresh_token': 'r1',
          }),
        ],
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'username': 'ada',
            'is_admin': false,
          }),
        ],
      });

      await controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'correct horse battery',
      );

      final AuthState state = stateOf(c);
      expect(state.status, AuthStatus.signedIn);
      expect(state.username, 'ada');
      expect(state.isAdmin, isFalse);
      expect(launched, isEmpty);
      final AuthTokens? stored = await c.read(tokenStoreProvider).read();
      expect(stored?.refreshToken, 'r1');
    });

    test('names the app and the platform for the device list', () async {
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'access_token': 'a1',
            'refresh_token': 'r1',
          }),
        ],
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
      });
      final ProviderContainer c = harnessWith(adapter);

      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      try {
        await controllerOf(c).signInWithPassword(
          username: 'ada',
          password: 'correct horse battery',
        );
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }

      final RequestOptions sent = adapter.requests
          .firstWhere((RequestOptions r) => r.path == kPasswordLoginPath);
      expect(sent.data, <String, String>{
        'username': 'ada',
        'password': 'correct horse battery',
        'device_label': 'Pick-a-Recipe',
        'platform': 'ios',
      });
      expect(clientPlatform(), 'android');
    });

    test('shows the rejection and stores nothing', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(401, <String, dynamic>{
            'error': 'Incorrect username or password.',
          }),
        ],
      });

      await controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'wrong',
      );

      // A rejection only reports; it does not sign anyone in or out (it used
      // to, as a side effect of a refresh attempt the 401 wrongly triggered).
      expect(stateOf(c).status, isNot(AuthStatus.signedIn));
      expect(stateOf(c).isBusy, isFalse);
      expect(stateOf(c).errorMessage, contains('Incorrect username'));
      expect(secureStore.values, isEmpty);
    });

    test('passes the throttle message through verbatim', () async {
      // The wait is the useful part; a generic "try again" would leave the user
      // tapping.
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(429, <String, dynamic>{
            'error': 'Too many attempts. Try again in 8 seconds.',
          }),
        ],
      });

      await controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'wrong',
      );

      expect(stateOf(c).errorMessage, contains('8 seconds'));
    });

    test('explains a server that only does single sign-on', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(400, <String, dynamic>{
            'error': 'This server uses single sign-on. Sign in with Keycloak.',
          }),
        ],
      });

      await controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'whatever',
      );

      expect(stateOf(c).errorMessage, contains('single sign-on'));
    });

    test('discards a pair the server will not then vouch for', () async {
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: <FakeReply>[const FakeReply(401)],
        kRefreshPath: <FakeReply>[const FakeReply(401)],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      });
      final ProviderContainer c = harnessWith(adapter);

      await signInAsAda(c);

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(await c.read(tokenStoreProvider).read(), isNull);
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'r1'},
      ]);
    });

    test('a /me that fails after sign-in ends that sign-in on the server',
        () async {
      // Otherwise the new family lives on with nothing on the device to use
      // or revoke it.
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: <FakeReply>[const FakeReply(503)],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      });
      final ProviderContainer c = harnessWith(adapter);

      await signInAsAda(c);

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).errorMessage, isNotNull);
      expect(stateOf(c).canResume, isFalse);
      expect(secureStore.values, isEmpty);
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'r1'},
      ]);
    });

    test('a new sign-in ends the kept pair it replaces', () async {
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      });
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);

      await signInAsAda(c);

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect(
        adapter.requests.map((RequestOptions r) => r.path),
        <String>[kPasswordLoginPath, kLogoutPath, kMobileMePath],
      );
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'refresh-1'},
      ]);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken, 'r1');
    });

    test('a server without logout does not hold up the new sign-in', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
        kLogoutPath: <FakeReply>[const FakeReply(404)],
      });
      await seed(c);

      await signInAsAda(c);

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken, 'r1');
    });

    test('a failed sign-in leaves a kept pair, and the offer to resume, alone',
        () async {
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[const FakeReply.timeout()],
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(429, <String, dynamic>{'error': 'Too many attempts.'}),
        ],
      });
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);
      await controllerOf(c).restore();

      await signInAsAda(c);

      expect(stateOf(c).errorMessage, 'Too many attempts.');
      expect(stateOf(c).canResume, isTrue);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken,
          'refresh-1');
      expect(adapter.callsTo(kLogoutPath), 0);
    });

    test('a second submit while busy does not send a second attempt', () async {
      // Otherwise a double tap spends two entries on the server's throttle
      // ladder for one intended sign-in.
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(401, <String, dynamic>{'error': 'nope'}),
        ],
      });
      final ProviderContainer c = harnessWith(adapter);

      final Future<void> first = controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'wrong',
      );
      final Future<void> second = controllerOf(c).signInWithPassword(
        username: 'ada',
        password: 'wrong',
      );
      await Future.wait(<Future<void>>[first, second]);

      expect(adapter.callsTo(kPasswordLoginPath), 1);
    });
  });

  group('completeSignIn', () {
    test('exchanges the code with the kept verifier and adopts the identity',
        () async {
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'username': 'ada',
            'is_admin': true,
          }),
        ],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      final String verifier = (await pending())!.verifier;

      expect(await controllerOf(c).completeSignIn(callback()), isTrue);

      final AuthState state = stateOf(c);
      expect(state.status, AuthStatus.signedIn);
      expect(state.username, 'ada');
      expect(state.isAdmin, isTrue);
      expect((await c.read(tokenStoreProvider).read())?.accessToken, 'a1');
      expect(await pending(), isNull);
      final RequestOptions sent = adapter.requests
          .firstWhere((RequestOptions r) => r.path == kTokenPath);
      expect(sent.data, <String, String>{
        'code': 'c1',
        'code_verifier': verifier,
        'device_label': 'Pick-a-Recipe',
        'platform': 'android',
      });
      expect(sent.followRedirects, isFalse);
    });

    test('a sign-on that replaces a kept pair sends it no bearer, then ends it',
        () async {
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: meAda,
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);
      await controllerOf(c).signIn();

      await controllerOf(c).completeSignIn(callback());

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect(
        adapter.requests.map((RequestOptions r) => r.path),
        <String>[kLoginUrlPath, kTokenPath, kLogoutPath, kMobileMePath],
      );
      expect(adapter.requests[1].headers.containsKey('Authorization'), isFalse);
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'refresh-1'},
      ]);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken, 'r1');
    });

    test('a refused code ends the attempt and leaves a kept pair alone',
        () async {
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[
          const FakeReply(400, <String, dynamic>{'error': 'invalid_grant'}),
        ],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);
      await controllerOf(c).signIn();

      expect(await controllerOf(c).completeSignIn(callback()), isTrue);

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).isBusy, isFalse);
      expect(stateOf(c).errorMessage,
          'Sign-in did not complete. Please try again.');
      expect(await pending(), isNull);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken,
          'refresh-1');
      expect(adapter.callsTo(kLogoutPath), 0);
    });

    test('a 401 from the exchange is not met with a refresh', () async {
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(401)],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);
      await controllerOf(c).signIn();

      await controllerOf(c).completeSignIn(callback());

      expect(adapter.callsTo(kTokenPath), 1);
      expect(adapter.callsTo(kRefreshPath), 0);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken,
          'refresh-1');
    });

    test('a timed-out exchange is not retried, and sign-in can start over',
        () async {
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply.timeout()],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();

      await controllerOf(c).completeSignIn(callback());

      expect(adapter.callsTo(kTokenPath), 1);
      expect(stateOf(c).errorMessage, contains('Could not reach'));
      expect(stateOf(c).isBusy, isFalse);
      expect(await pending(), isNull);

      await controllerOf(c).signIn();
      expect(launched, hasLength(2));
    });

    test('shows a matching identity provider error and ends the attempt',
        () async {
      final ProviderContainer c = harness(sso());
      await controllerOf(c).signIn();

      final bool answered = await controllerOf(c).completeSignIn(
        callback(query: 'error=not_authorized&state=nonce-1'),
      );

      expect(answered, isTrue);
      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).errorMessage, contains('not authorized'));
      expect(await pending(), isNull);
      expect(await c.read(tokenStoreProvider).read(), isNull);
    });

    test('a callback for any other sign-in leaves the live one alone',
        () async {
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();

      for (final Uri link in <Uri>[
        callback(query: 'code=c1&state=forged'),
        callback(query: 'error=not_authorized&state=forged'),
        callback(query: 'code=c1'),
        Uri.parse('par://auth/callback#access_token=a&refresh_token=r'),
        Uri.parse('par://recipes/42'),
      ]) {
        expect(await controllerOf(c).completeSignIn(link), isFalse,
            reason: '$link');
      }

      expect(stateOf(c).isBusy, isTrue);
      expect(stateOf(c).errorMessage, isNull);
      expect((await pending())?.state, 'nonce-1');
      expect(adapter.callsTo(kTokenPath), 0);
    });

    test('a code is only redeemed at the server that issued it', () async {
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      serverUrl = 'https://elsewhere.example.com';
      c.invalidate(dioProvider);

      expect(await controllerOf(c).completeSignIn(callback()), isFalse);

      expect(adapter.callsTo(kTokenPath), 0);
      expect((await pending())?.state, 'nonce-1');
    });

    test('a matching callback without a code ends the attempt', () async {
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();

      expect(
        await controllerOf(c).completeSignIn(callback(query: 'state=nonce-1')),
        isTrue,
      );

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).errorMessage,
          'Sign-in did not complete. Please try again.');
      expect(await pending(), isNull);
      expect(adapter.callsTo(kTokenPath), 0);
    });

    test('an exchange refused with 503 says mobile sign-in is off', () async {
      final ProviderContainer c = harness(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(503)],
      }));
      await controllerOf(c).signIn();

      await controllerOf(c).completeSignIn(callback());

      expect(stateOf(c).errorMessage,
          'Mobile sign-in is not enabled on this server.');
      expect(await pending(), isNull);
    });

    test('a sign-out during the claim wins over the callback', () async {
      final Completer<void> release = Completer<void>();
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      secureStore.holds['auth.pending_sign_in'] = release.future;

      final Future<bool> claim = controllerOf(c).completeSignIn(callback());
      while (secureStore.holds.isNotEmpty) {
        await Future<void>.delayed(Duration.zero);
      }
      final Future<void> signOut = controllerOf(c).signOut();
      release.complete();

      expect(await claim, isFalse);
      await signOut;
      expect(adapter.callsTo(kTokenPath), 0);
      expect(await pending(), isNull);
      expect(stateOf(c).status, AuthStatus.signedOut);
    });

    test('an attempt older than ten minutes is refused and dropped', () async {
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      now = now.add(const Duration(minutes: 11));

      expect(await controllerOf(c).completeSignIn(callback()), isFalse);

      expect(await pending(), isNull);
      expect(adapter.callsTo(kTokenPath), 0);
    });

    test('a callback delivered twice is exchanged once', () async {
      // app_links can hand over the same link as the initial link and on
      // the stream.
      final Completer<void> release = Completer<void>();
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: meAda,
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      adapter.holds[kTokenPath] = release.future;

      final Future<bool> first = controllerOf(c).completeSignIn(callback());
      final Future<bool> second = controllerOf(c).completeSignIn(callback());
      expect(await second, isFalse);
      release.complete();

      expect(await first, isTrue);
      expect(adapter.callsTo(kTokenPath), 1);
      expect(stateOf(c).status, AuthStatus.signedIn);
    });

    test('a callback that cold-starts the app is answered from storage',
        () async {
      await controllerOf(harness(sso())).signIn();
      // A new process: only the secure store carries over.
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: meAda,
      });
      final ProviderContainer c = harnessWith(adapter);
      expect(stateOf(c).status, AuthStatus.checking);

      expect(await controllerOf(c).completeSignIn(callback()), isTrue);

      expect(
        adapter.requests.map((RequestOptions r) => r.path),
        <String>[kTokenPath, kMobileMePath],
      );
      expect(stateOf(c).status, AuthStatus.signedIn);
    });

    test('a pair that arrives after a sign-out is ended, not stored',
        () async {
      final Completer<void> release = Completer<void>();
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      adapter.holds[kTokenPath] = release.future;

      final Future<bool> exchange = controllerOf(c).completeSignIn(callback());
      await untilSent(adapter, kTokenPath);
      await controllerOf(c).signOut();
      release.complete();
      await exchange;

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(await c.read(tokenStoreProvider).read(), isNull);
      expect(adapter.callsTo(kMobileMePath), 0);
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'r1'},
      ]);
    });

    test('a pair that arrives after a server switch is dropped', () async {
      final Completer<void> release = Completer<void>();
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      adapter.holds[kTokenPath] = release.future;

      final Future<bool> exchange = controllerOf(c).completeSignIn(callback());
      await untilSent(adapter, kTokenPath);
      // What the Change button does.
      serverUrl = 'https://elsewhere.example.com';
      c.invalidate(dioProvider);
      await controllerOf(c).signOut(revoke: false);
      release.complete();
      await exchange;

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(await c.read(tokenStoreProvider).read(), isNull);
      // Never to the new server: the pair is the old one's.
      expect(adapter.callsTo(kLogoutPath), 0);
      expect(adapter.callsTo(kMobileMePath), 0);
    });

    test('a check that fails after a newer sign-in leaves that one alone',
        () async {
      final Completer<void> release = Completer<void>();
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kPasswordLoginPath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'access_token': 'a2',
            'refresh_token': 'r2',
          }),
        ],
        // Replies are taken when a request is answered, so the held check
        // gets the last one.
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
          const FakeReply(503),
        ],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();
      adapter.holds[kMobileMePath] = release.future;

      final Future<bool> signOn = controllerOf(c).completeSignIn(callback());
      await untilSent(adapter, kMobileMePath);
      await controllerOf(c).signOut();
      await signInAsAda(c);
      expect(stateOf(c).status, AuthStatus.signedIn);
      release.complete();
      await signOn;

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect(stateOf(c).username, 'ada');
      expect(stateOf(c).errorMessage, isNull);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken, 'r2');
      // The sign-out's revoke, then the failed sign-on's own; never r2.
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'r1'},
        <String, String>{'refresh_token': 'r1'},
      ]);
    });

    test('discards tokens the server will not vouch for', () async {
      final FakeAdapter adapter = FakeAdapter(sso(<String, List<FakeReply>>{
        kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
        kMobileMePath: <FakeReply>[const FakeReply(401)],
        kRefreshPath: <FakeReply>[const FakeReply(401)],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      }));
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();

      await controllerOf(c).completeSignIn(callback());

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(await c.read(tokenStoreProvider).read(), isNull);
      expect(logoutsSent(adapter), <Object?>[
        <String, String>{'refresh_token': 'r1'},
      ]);
    });
  });

  group('restore', () {
    test('drops a browser sign-in that ran out while the app was closed',
        () async {
      await controllerOf(harness(sso())).signIn();
      now = now.add(const Duration(minutes: 11));
      final ProviderContainer c = harness(<String, List<FakeReply>>{});

      await controllerOf(c).restore();

      expect(await pending(), isNull);
      expect(stateOf(c).status, AuthStatus.signedOut);
    });

    test('with no stored tokens goes straight to signed out', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{});

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedOut);
    });

    test('revalidates stored tokens against the backend', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
      });
      await seed(c);

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect(stateOf(c).username, 'ada');
      expect(stateOf(c).isAdmin, isFalse);
    });

    test('drops a session the backend no longer accepts', () async {
      // Covers a revoked or group-removed account: stale tokens must not
      // survive on the device just because they parse.
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[const FakeReply(401)],
        kRefreshPath: <FakeReply>[const FakeReply(401)],
      });
      await seed(c);

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).canResume, isFalse);
      expect(await c.read(tokenStoreProvider).read(), isNull);
    });

    test('a silent refresh keeps the user signed in', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[
          const FakeReply(401),
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
        kRefreshPath: <FakeReply>[
          const FakeReply(200, <String, dynamic>{
            'access_token': 'a2',
            'refresh_token': 'r2',
          }),
        ],
      });
      await seed(c);

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect(stateOf(c).username, 'ada');
      expect((await c.read(tokenStoreProvider).read())?.accessToken, 'a2');
    });

    test('an outage keeps the pair, and a retry picks the session up',
        () async {
      // First launch: /me is refused, and the refresh meant to rescue it hits
      // a server error. Neither is a verdict on the session.
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[
          const FakeReply(401),
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
        kRefreshPath: <FakeReply>[const FakeReply(503)],
      });
      await seed(c);

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).errorMessage, isNotNull);
      expect(stateOf(c).canResume, isTrue);
      expect((await c.read(tokenStoreProvider).read())?.refreshToken,
          'refresh-1');

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedIn);
      expect(stateOf(c).username, 'ada');
      expect(stateOf(c).canResume, isFalse);
    });

    test('a retry tapped twice asks the server once', () async {
      final Completer<void> release = Completer<void>();
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[
          const FakeReply.timeout(),
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
      });
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);
      await controllerOf(c).restore();
      adapter.holds[kMobileMePath] = release.future;

      final Future<void> first = controllerOf(c).restore();
      final Future<void> second = controllerOf(c).restore();
      expect(stateOf(c).isBusy, isTrue);
      release.complete();
      await Future.wait(<Future<void>>[first, second]);

      expect(adapter.callsTo(kMobileMePath), 2);
      expect(stateOf(c).status, AuthStatus.signedIn);
    });

    test('an unreachable server keeps the pair too', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[const FakeReply.timeout()],
      });
      await seed(c);

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(stateOf(c).errorMessage, contains('Could not reach'));
      expect(stateOf(c).canResume, isTrue);
      expect(await c.read(tokenStoreProvider).read(), isNotNull);
    });
  });

  group('signOut', () {
    test('ends the sign-in on the server, then clears the device', () async {
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      });
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);

      await controllerOf(c).signOut();

      final RequestOptions sent = adapter.requests.single;
      expect(sent.path, kLogoutPath);
      expect(sent.data, <String, String>{'refresh_token': 'refresh-1'});
      expect(sent.headers.containsKey('Authorization'), isFalse);
      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(secureStore.values, isEmpty);
    });

    test('ends a browser sign-in in progress', () async {
      final FakeAdapter adapter = FakeAdapter(sso());
      final ProviderContainer c = harnessWith(adapter);
      await controllerOf(c).signIn();

      await controllerOf(c).signOut();

      expect(await pending(), isNull);
      expect(await controllerOf(c).completeSignIn(callback()), isFalse);
      expect(adapter.callsTo(kTokenPath), 0);
    });

    test('clears the device even when the server cannot be told', () async {
      final ProviderContainer c = harness(<String, List<FakeReply>>{
        kLogoutPath: <FakeReply>[const FakeReply.timeout()],
      });
      await seed(c);

      await controllerOf(c).signOut();

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(secureStore.values, isEmpty);
    });

    test('the sign-out a refused refresh forces stays local', () async {
      final FakeAdapter adapter = FakeAdapter(<String, List<FakeReply>>{
        kMobileMePath: <FakeReply>[const FakeReply(401)],
        kRefreshPath: <FakeReply>[const FakeReply(401)],
        kLogoutPath: <FakeReply>[const FakeReply(204)],
      });
      final ProviderContainer c = harnessWith(adapter);
      await seed(c);

      await controllerOf(c).restore();

      expect(stateOf(c).status, AuthStatus.signedOut);
      expect(secureStore.values, isEmpty);
      expect(adapter.callsTo(kLogoutPath), 0);
    });
  });
}
