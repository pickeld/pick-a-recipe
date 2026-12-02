import 'core/deep_links.dart';
import 'features/auth/auth_controller.dart';
import 'features/auth/server_controller.dart';

/// Runs once the first frame is up: restores the server, answers a sign-in
/// callback that cold-started the app, then checks the stored session.
///
/// Always ends with the session checked unless a callback stored a new pair,
/// so the app leaves the splash even when answering a callback throws.
Future<void> startUp({
  required DeepLinkService links,
  required ServerController server,
  required AuthController auth,
}) async {
  // Server first: neither a stored session nor a sign-in callback can be
  // checked before the app knows which instance it belongs to. Links are
  // collected meanwhile, and handled once it does.
  await Future.wait(<Future<void>>[links.start(), server.restore()]);
  bool adopted = false;
  try {
    for (final Uri uri in links.deliver(auth.completeSignIn)) {
      adopted =
          await auth.answerCallback(uri) == CallbackOutcome.adopted || adopted;
    }
  } finally {
    // A callback goes before the stored session: checking that first would
    // spend part of the code's 60 seconds, and could finish after the new
    // session and overwrite it. One that ended without a new pair leaves any
    // kept session to be checked as usual.
    if (!adopted) await auth.restore();
  }
}
