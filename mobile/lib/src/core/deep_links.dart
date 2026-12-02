import 'dart:async';

import 'package:app_links/app_links.dart';

/// Bridges incoming deep links to a callback.
///
/// Covers both entry points: [AppLinks.getInitialLink] for the link that cold
/// started the app, and the stream for links delivered while it is already
/// running (the usual case, since sign-in leaves the app in the background).
/// The same link may arrive through both.
class DeepLinkService {
  DeepLinkService({AppLinks? appLinks}) : _appLinks = appLinks ?? AppLinks();

  final AppLinks _appLinks;
  StreamSubscription<Uri>? _subscription;
  void Function(Uri uri)? _onLink;
  final List<Uri> _held = <Uri>[];

  /// Starts listening. Links are held until [deliver] says where they go, so
  /// one that arrives while the app is still starting up is not lost.
  Future<void> start() async {
    _subscription = _appLinks.uriLinkStream.listen(_receive);
    final Uri? initial;
    try {
      initial = await _appLinks.getInitialLink();
    } on Exception {
      // No way to ask (a platform without the plugin, for one). Startup must
      // go on regardless.
      return;
    }
    if (initial != null) _receive(initial);
  }

  /// Sends later links straight to [onLink], and returns the ones held so far
  /// for the caller to handle first.
  List<Uri> deliver(void Function(Uri uri) onLink) {
    _onLink = onLink;
    final List<Uri> held = List<Uri>.of(_held);
    _held.clear();
    return held;
  }

  void _receive(Uri uri) {
    final void Function(Uri uri)? onLink = _onLink;
    if (onLink == null) {
      _held.add(uri);
    } else {
      onLink(uri);
    }
  }

  Future<void> dispose() async {
    await _subscription?.cancel();
    _subscription = null;
  }
}
