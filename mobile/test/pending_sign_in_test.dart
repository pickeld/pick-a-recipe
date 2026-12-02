import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:pickarecipe/src/features/auth/pending_sign_in.dart';

import 'support/fakes.dart';

void main() {
  const String key = 'auth.pending_sign_in';
  final DateTime now = DateTime.utc(2026, 12, 2, 12);
  late FakeSecureStore secureStore;
  late PendingSignInStore store;

  setUp(() {
    secureStore = FakeSecureStore();
    store = PendingSignInStore(secureStore);
  });

  Map<String, Object> record() => <String, Object>{
        'verifier': 'v1',
        'state': 'nonce-1',
        'server': 'https://recipes.example.com',
        'created_at': now.millisecondsSinceEpoch,
      };

  test('reads back what it saved', () async {
    await store.save(
      PendingSignIn(
        verifier: 'v1',
        state: 'nonce-1',
        server: 'https://recipes.example.com',
        createdAt: now,
      ),
    );

    final PendingSignIn? read = await store.read();

    expect(read?.verifier, 'v1');
    expect(read?.state, 'nonce-1');
    expect(read?.server, 'https://recipes.example.com');
    expect(read?.createdAt, now);
  });

  test('a record that is not JSON reads as none', () async {
    secureStore.values[key] = '{"verifier": "v1",';

    expect(await store.read(), isNull);
  });

  test('a record missing a field reads as none', () async {
    for (final String field in record().keys) {
      secureStore.values[key] = jsonEncode(record()..remove(field));

      expect(await store.read(), isNull, reason: field);
    }
  });

  test('a record dated in the future reads back expired', () async {
    secureStore.values[key] = jsonEncode(
      record()
        ..['created_at'] =
            now.add(const Duration(minutes: 1)).millisecondsSinceEpoch,
    );

    final PendingSignIn? read = await store.read();

    expect(read, isNotNull);
    expect(read!.isExpiredAt(now), isTrue);
  });
}
