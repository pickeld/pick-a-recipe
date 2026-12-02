import 'dart:async';

import 'package:app_links/app_links.dart';
import 'package:dio/dio.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/config/app_config.dart';
import 'package:pickarecipe/src/core/api_client.dart';
import 'package:pickarecipe/src/core/deep_links.dart';
import 'package:pickarecipe/src/core/providers.dart';
import 'package:pickarecipe/src/core/token_store.dart';
import 'package:pickarecipe/src/features/auth/auth_callback.dart';
import 'package:pickarecipe/src/features/auth/auth_controller.dart';
import 'package:pickarecipe/src/features/auth/auth_state.dart';
import 'package:pickarecipe/src/features/auth/pending_sign_in.dart';
import 'package:pickarecipe/src/features/auth/server_controller.dart';
import 'package:pickarecipe/src/startup.dart';

import 'support/fakes.dart';

/// Hands over a fixed initial link, and stream links as a test adds them.
class FakeAppLinks implements AppLinks {
  FakeAppLinks({this.initial, this.initialError});

  final Uri? initial;
  final Exception? initialError;
  final StreamController<Uri> stream = StreamController<Uri>();

  @override
  Stream<Uri> get uriLinkStream => stream.stream;

  @override
  Future<Uri?> getInitialLink() async {
    final Exception? error = initialError;
    if (error != null) throw error;
    return initial;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A keystore whose delete of the pending sign-in fails.
class FailingDeleteStore extends FakeSecureStore {
  @override
  Future<void> delete(String key) async {
    if (key == 'auth.pending_sign_in') {
      throw PlatformException(code: 'keystore');
    }
    await super.delete(key);
  }
}

void main() {
  const String server = 'https://recipes.example.com';
  final DateTime now = DateTime.utc(2026, 12, 2, 12);
  late FakeSecureStore secureStore;
  late FakeAdapter wire;

  setUp(() {
    secureStore = FakeSecureStore();
  });

  Future<void> seed(FakeSecureStore store) async {
    store.values['server.base_url'] = server;
    await PendingSignInStore(store).save(
      PendingSignIn(
        verifier: 'v1',
        state: 'nonce-1',
        server: server,
        createdAt: now,
      ),
    );
  }

  Future<void> seedPair(FakeSecureStore store) => TokenStore(store).save(
        const AuthTokens(accessToken: 'access-1', refreshToken: 'refresh-1'),
      );

  /// One fake transport for the server probe and the API alike, so the
  /// order of every request is on record.
  ProviderContainer harness(
    Map<String, List<FakeReply>> replies, {
    FakeSecureStore? store,
  }) {
    wire = FakeAdapter(<String, List<FakeReply>>{
      kAuthStatusPath: <FakeReply>[
        const FakeReply(200, <String, dynamic>{
          'sso_enabled': true,
          'mobile_auth_enabled': true,
        }),
      ],
      ...replies,
    });
    final ProviderContainer container = ProviderContainer(
      overrides: [
        secureStoreProvider.overrideWithValue(store ?? secureStore),
        configProvider.overrideWithValue(const AppConfig(flavor: 'prod')),
        clockProvider.overrideWithValue(() => now),
        probeClientFactoryProvider.overrideWithValue(
          (String baseUrl) =>
              Dio(BaseOptions(baseUrl: baseUrl))..httpClientAdapter = wire,
        ),
        dioProvider.overrideWith(
          (Ref ref) => createApiClient(
            baseUrl: ref.watch(
              serverControllerProvider.select((s) => s.baseUrl ?? ''),
            ),
            tokenStore: ref.watch(tokenStoreProvider),
            onSignedOut: () async => ref
                .read(authControllerProvider.notifier)
                .signOut(revoke: false),
            adapter: wire,
          ),
        ),
      ],
    );
    addTearDown(container.dispose);
    return container;
  }

  Future<void> run(ProviderContainer c, FakeAppLinks links) {
    addTearDown(links.stream.close);
    return startUp(
      links: DeepLinkService(appLinks: links),
      server: c.read(serverControllerProvider.notifier),
      auth: c.read(authControllerProvider.notifier),
    );
  }

  AuthState stateOf(ProviderContainer c) => c.read(authControllerProvider);
  List<String> paths() =>
      wire.requests.map((RequestOptions r) => r.path).toList();

  final Uri answer = Uri.parse('$kAuthCallbackUri?code=c1&state=nonce-1');

  const Map<String, dynamic> freshPair = <String, dynamic>{
    'access_token': 'a1',
    'refresh_token': 'r1',
  };
  const List<FakeReply> meAda = <FakeReply>[
    FakeReply(200, <String, dynamic>{'username': 'ada'}),
  ];

  Future<void> untilSent(String path) async {
    while (wire.callsTo(path) == 0) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  test('a link that arrives during the server restore waits for it',
      () async {
    await seed(secureStore);
    final ProviderContainer c = harness(<String, List<FakeReply>>{
      kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
      kMobileMePath: meAda,
    });
    final Completer<void> release = Completer<void>();
    wire.holds[kAuthStatusPath] = release.future;
    final FakeAppLinks links = FakeAppLinks();

    final Future<void> started = run(c, links);
    await untilSent(kAuthStatusPath);
    links.stream.add(answer);
    await pumpEventQueue();
    expect(wire.callsTo(kTokenPath), 0);
    release.complete();
    await started;

    expect(paths(), <String>[kAuthStatusPath, kTokenPath, kMobileMePath]);
    expect(stateOf(c).status, AuthStatus.signedIn);
  });

  test('an answered callback goes before the stored session, which is not '
      'checked', () async {
    await seed(secureStore);
    await seedPair(secureStore);
    final ProviderContainer c = harness(<String, List<FakeReply>>{
      kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
      kLogoutPath: <FakeReply>[const FakeReply(204)],
      kMobileMePath: meAda,
    });

    await run(c, FakeAppLinks(initial: answer));

    // One /me, the new pair's: restore() would have sent another.
    expect(paths(),
        <String>[kAuthStatusPath, kTokenPath, kLogoutPath, kMobileMePath]);
    expect(stateOf(c).status, AuthStatus.signedIn);
    expect((await TokenStore(secureStore).read())?.refreshToken, 'r1');
  });

  test('the initial link and its stream copy are exchanged once', () async {
    await seed(secureStore);
    final ProviderContainer c = harness(<String, List<FakeReply>>{
      kTokenPath: <FakeReply>[const FakeReply(200, freshPair)],
      kMobileMePath: meAda,
    });
    final Completer<void> release = Completer<void>();
    wire.holds[kAuthStatusPath] = release.future;
    final FakeAppLinks links = FakeAppLinks(initial: answer);

    final Future<void> started = run(c, links);
    await untilSent(kAuthStatusPath);
    links.stream.add(answer);
    await pumpEventQueue();
    release.complete();
    await started;

    expect(wire.callsTo(kTokenPath), 1);
    expect(wire.callsTo(kMobileMePath), 1);
    expect(stateOf(c).status, AuthStatus.signedIn);
  });

  test('an unrelated link leaves the stored session to be checked', () async {
    await seed(secureStore);
    await seedPair(secureStore);
    final ProviderContainer c =
        harness(<String, List<FakeReply>>{kMobileMePath: meAda});

    await run(c, FakeAppLinks(initial: Uri.parse('par://recipes/42')));

    expect(paths(), <String>[kAuthStatusPath, kMobileMePath]);
    expect(stateOf(c).status, AuthStatus.signedIn);
    expect((await PendingSignInStore(secureStore).read())?.state, 'nonce-1');
  });

  test('no way to ask for the initial link still checks the session',
      () async {
    await seedPair(secureStore);
    secureStore.values['server.base_url'] = server;
    final ProviderContainer c =
        harness(<String, List<FakeReply>>{kMobileMePath: meAda});

    await run(
      c,
      FakeAppLinks(initialError: PlatformException(code: 'unavailable')),
    );

    expect(stateOf(c).status, AuthStatus.signedIn);
  });

  test('a callback that throws still leaves the splash', () async {
    final FailingDeleteStore store = FailingDeleteStore();
    await seed(store);
    final ProviderContainer c = harness(
      <String, List<FakeReply>>{},
      store: store,
    );

    await expectLater(
      run(c, FakeAppLinks(initial: answer)),
      throwsA(isA<PlatformException>()),
    );

    expect(stateOf(c).status, AuthStatus.signedOut);
    expect(wire.callsTo(kTokenPath), 0);
  });

  test('a failed callback lets the kept session be picked up', () async {
    await seed(secureStore);
    await seedPair(secureStore);
    final ProviderContainer c = harness(<String, List<FakeReply>>{
      kTokenPath: <FakeReply>[
        const FakeReply(400, <String, dynamic>{'error': 'invalid_grant'}),
      ],
      kMobileMePath: meAda,
    });

    await run(c, FakeAppLinks(initial: answer));

    expect(paths(), <String>[kAuthStatusPath, kTokenPath, kMobileMePath]);
    expect(stateOf(c).status, AuthStatus.signedIn);
    expect((await TokenStore(secureStore).read())?.refreshToken, 'refresh-1');
  });

  test('a failed callback with no kept session keeps its message', () async {
    await seed(secureStore);
    final ProviderContainer c = harness(<String, List<FakeReply>>{
      kTokenPath: <FakeReply>[
        const FakeReply(400, <String, dynamic>{'error': 'invalid_grant'}),
      ],
    });

    await run(c, FakeAppLinks(initial: answer));

    expect(stateOf(c).status, AuthStatus.signedOut);
    expect(stateOf(c).errorMessage,
        'Sign-in did not complete. Please try again.');
    expect(wire.callsTo(kMobileMePath), 0);
  });
}
