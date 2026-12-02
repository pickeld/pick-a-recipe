import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/core/token_store.dart';

import 'support/fakes.dart';

void main() {
  late FakeSecureStore store;
  late TokenStore tokens;

  setUp(() {
    store = FakeSecureStore();
    tokens = TokenStore(store);
  });

  test('round-trips a token pair', () async {
    await tokens.save(
      const AuthTokens(accessToken: 'aaa', refreshToken: 'rrr'),
    );

    final AuthTokens? read = await tokens.read();
    expect(read?.accessToken, 'aaa');
    expect(read?.refreshToken, 'rrr');
  });

  test('reads null when nothing is stored', () async {
    expect(await tokens.read(), isNull);
  });

  test('a partial pair reads as no session', () async {
    // An access token with no refresh token cannot be renewed, so treating it
    // as a session would strand the user at the first 401.
    store.values['auth.access_token'] = 'aaa';

    expect(await tokens.read(), isNull);
  });

  test('clear removes both halves', () async {
    await tokens.save(
      const AuthTokens(accessToken: 'aaa', refreshToken: 'rrr'),
    );

    await tokens.clear();

    expect(store.values, isEmpty);
    expect(await tokens.read(), isNull);
  });

  test('conditional writes and clears only touch the pair they expect',
      () async {
    const AuthTokens first = AuthTokens(accessToken: 'a1', refreshToken: 'r1');
    const AuthTokens second = AuthTokens(accessToken: 'a2', refreshToken: 'r2');

    // Cleared, then a late answer for the old pair arrives.
    await tokens.save(first);
    await tokens.clear();
    expect(await tokens.replace(first, second), isFalse);
    expect(store.values, isEmpty);

    await tokens.save(second);
    expect(await tokens.clearIf(first), isFalse);
    expect((await tokens.read())?.refreshToken, 'r2');
    expect(await tokens.replace(second, first), isTrue);
    expect(await tokens.clearIf(first), isTrue);
    expect(store.values, isEmpty);
  });

  test('the session changes with each sign-in and sign-out, not a rotation',
      () async {
    const AuthTokens first = AuthTokens(accessToken: 'a1', refreshToken: 'r1');
    const AuthTokens second = AuthTokens(accessToken: 'a2', refreshToken: 'r2');
    Future<int> session() async => (await tokens.readSession()).session;

    final int empty = await session();
    await tokens.save(first);
    final int signedIn = await session();
    expect(signedIn, isNot(empty));

    expect(await tokens.replace(first, second), isTrue);
    expect(await session(), signedIn);
    expect((await tokens.readSession()).tokens?.refreshToken, 'r2');

    expect(await tokens.clearIf(first), isFalse);
    expect(await session(), signedIn);
    expect(await tokens.clearIf(second), isTrue);
    final int cleared = await session();
    expect(cleared, isNot(signedIn));

    await tokens.clear();
    expect(await session(), isNot(cleared));
  });

  test('tokens are not stored under guessable plaintext-ish keys', () async {
    await tokens.save(
      const AuthTokens(accessToken: 'aaa', refreshToken: 'rrr'),
    );

    // Namespaced keys keep them from colliding with other secure-storage users.
    expect(store.values.keys, everyElement(startsWith('auth.')));
  });
}
