import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/config/app_config.dart';
import 'package:pickarecipe/src/core/api_client.dart';
import 'package:pickarecipe/src/core/providers.dart';
import 'package:pickarecipe/src/core/token_store.dart';
import 'package:pickarecipe/src/features/auth/auth_controller.dart';
import 'package:pickarecipe/src/features/auth/auth_state.dart';
import 'package:pickarecipe/src/features/auth/login_screen.dart';
import 'package:pickarecipe/src/features/auth/server_controller.dart';

import 'support/fakes.dart';

const Map<String, dynamic> _localReady = <String, dynamic>{
  'local_auth_enabled': true,
  'sso_enabled': false,
  'setup_required': false,
  'mobile_auth_enabled': true,
};

void main() {
  late FakeSecureStore secureStore;
  late FakeAdapter statusWire;
  late FakeAdapter apiWire;

  /// A saved server that answers, and an app API whose replies the test sets.
  Future<ProviderContainer> harness({
    required List<FakeReply> status,
    required List<FakeReply> me,
    bool keptPair = true,
  }) async {
    secureStore = FakeSecureStore();
    await secureStore.write('server.base_url', 'https://recipes.example.com');
    statusWire = FakeAdapter(<String, List<FakeReply>>{
      kAuthStatusPath: status,
    });
    apiWire = FakeAdapter(<String, List<FakeReply>>{kMobileMePath: me});
    final ProviderContainer c = ProviderContainer(
      overrides: [
        secureStoreProvider.overrideWithValue(secureStore),
        configProvider.overrideWithValue(const AppConfig(flavor: 'prod')),
        probeClientFactoryProvider.overrideWithValue((String baseUrl) {
          return Dio(BaseOptions(baseUrl: baseUrl))
            ..httpClientAdapter = statusWire;
        }),
        dioProvider.overrideWith(
          (Ref ref) => createApiClient(
            baseUrl: 'https://recipes.example.com',
            tokenStore: ref.watch(tokenStoreProvider),
            onSignedOut: () async => ref
                .read(authControllerProvider.notifier)
                .signOut(revoke: false),
            adapter: apiWire,
          ),
        ),
      ],
    );
    addTearDown(c.dispose);
    if (keptPair) {
      await c
          .read(tokenStoreProvider)
          .save(const AuthTokens(accessToken: 'a', refreshToken: 'r'));
    }
    await c.read(serverControllerProvider.notifier).restore();
    await c.read(authControllerProvider.notifier).restore();
    return c;
  }

  Future<void> show(WidgetTester tester, ProviderContainer c) =>
      tester.pumpWidget(
        UncontrolledProviderScope(
          container: c,
          child: const MaterialApp(home: LoginScreen()),
        ),
      );

  /// Dio needs both real and fake time to pass before a reply lands.
  Future<void> tapAndWait(WidgetTester tester, String label) async {
    await tester.tap(find.text(label));
    for (int i = 0; i < 20; i++) {
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 5)),
      );
      await tester.pump(const Duration(milliseconds: 10));
    }
  }

  testWidgets('a session kept through a failed /me can be resumed', (
    WidgetTester tester,
  ) async {
    // The server answers its status, so the sign-in form shows, but /me did
    // not: before, the only way back was to sign in again.
    final ProviderContainer c = (await tester.runAsync(
      () => harness(
        status: <FakeReply>[const FakeReply(200, _localReady)],
        me: <FakeReply>[
          const FakeReply.timeout(),
          const FakeReply(200, <String, dynamic>{'username': 'ada'}),
        ],
      ),
    ))!;
    await show(tester, c);

    expect(find.text('Sign in'), findsOneWidget);
    expect(find.text('Try again'), findsOneWidget);

    await tapAndWait(tester, 'Try again');

    expect(statusWire.callsTo(kAuthStatusPath), 2);
    expect(apiWire.callsTo(kMobileMePath), 2);
    expect(c.read(authControllerProvider).status, AuthStatus.signedIn);
  });

  testWidgets('the session is not re-checked while the server is still down', (
    WidgetTester tester,
  ) async {
    final ProviderContainer c = (await tester.runAsync(
      () => harness(
        status: <FakeReply>[
          const FakeReply(200, _localReady),
          const FakeReply(503),
        ],
        me: <FakeReply>[const FakeReply.timeout()],
      ),
    ))!;
    await show(tester, c);

    await tapAndWait(tester, 'Try again');

    expect(statusWire.callsTo(kAuthStatusPath), 2);
    expect(apiWire.callsTo(kMobileMePath), 1);
    expect(c.read(authControllerProvider).canResume, isTrue);
    expect(find.text('Try again'), findsOneWidget);
  });

  testWidgets('with nothing kept there is nothing to resume', (
    WidgetTester tester,
  ) async {
    final ProviderContainer c = (await tester.runAsync(
      () => harness(
        status: <FakeReply>[const FakeReply(200, _localReady)],
        me: <FakeReply>[],
        keptPair: false,
      ),
    ))!;
    await show(tester, c);

    expect(find.text('Sign in'), findsOneWidget);
    expect(find.text('Try again'), findsNothing);
  });

  testWidgets('changing server drops the offer to resume', (
    WidgetTester tester,
  ) async {
    final ProviderContainer c = (await tester.runAsync(
      () => harness(
        status: <FakeReply>[const FakeReply(200, _localReady)],
        me: <FakeReply>[const FakeReply.timeout()],
      ),
    ))!;
    statusWire = FakeAdapter(<String, List<FakeReply>>{
      kLogoutPath: <FakeReply>[const FakeReply(204)],
    });
    await show(tester, c);

    await tapAndWait(tester, 'Change');

    expect(c.read(authControllerProvider).canResume, isFalse);
    expect(secureStore.values, isEmpty);
  });
}
