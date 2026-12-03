import UIKit

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {}

/// Named in Config/Info.plist's scene manifest.
final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private var coordinator: AppCoordinator?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession,
               options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        let window = UIWindow(windowScene: windowScene)
        let coordinator = AppCoordinator(window: window)
        coordinator.start()
        window.makeKeyAndVisible()
        self.window = window
        self.coordinator = coordinator
    }

    /// Nothing is routed from here yet (deep links come with P1-7), and a `par://auth/*`
    /// link never will be: the browser sign-in's callback comes only from its
    /// ASWebAuthenticationSession, so one that arrives here came from somewhere else.
    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {}

    func sceneDidDisconnect(_ scene: UIScene) {
        coordinator?.stop()
        coordinator = nil
    }
}
