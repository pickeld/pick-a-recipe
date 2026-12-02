// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.hotwire

import android.app.Application
import dev.hotwire.core.config.Hotwire
import dev.hotwire.core.turbo.config.PathConfiguration
import dev.hotwire.core.turbo.visit.VisitProposal
import dev.hotwire.navigation.activities.HotwireActivity
import dev.hotwire.navigation.config.defaultFragmentDestination
import dev.hotwire.navigation.config.registerFragmentDestinations
import dev.hotwire.navigation.config.registerRouteDecisionHandlers
import dev.hotwire.navigation.navigator.NavigatorConfiguration
import dev.hotwire.navigation.routing.BrowserTabRouteDecisionHandler
import dev.hotwire.navigation.routing.Router
import dev.hotwire.navigation.routing.SystemNavigationRouteDecisionHandler

class SpikeApp : Application() {
    override fun onCreate() {
        super.onCreate()
        // The bundled asset loads synchronously; there is no remote path configuration.
        Hotwire.loadPathConfiguration(this, PathConfiguration.Location(assetFilePath = "json/path-configuration.json"))
        Hotwire.defaultFragmentDestination = ParWebFragment::class
        Hotwire.registerFragmentDestinations(ParWebFragment::class)
        Hotwire.registerRouteDecisionHandlers(
            SpikeRouteHandler(),
            BrowserTabRouteDecisionHandler(),
            SystemNavigationRouteDecisionHandler(),
        )
        // No Hotwire bridge components are registered, so Hotwire never initializes its Bridge.
        Hotwire.config.originTrustPolicy = SpikeTrustPolicy
        Hotwire.config.logger = SpikeLogger
        Hotwire.config.webViewDebuggingEnabled = BuildConfig.DEBUG
        Hotwire.config.makeCustomWebView = { context -> ParWebView(context as HotwireHost) }
    }
}

/** Same-origin proposals: our routing rules, then Hotwire's in-app navigation. */
class SpikeRouteHandler : Router.RouteDecisionHandler {
    override val name = "par-spike"

    override fun matches(proposal: VisitProposal, configuration: NavigatorConfiguration): Boolean {
        val trusted = SpikeTrustPolicy.origin?.toString()?.let(ParProtocol::originOf) ?: return false
        return ParProtocol.originOf(proposal.location) == trusted
    }

    override fun handle(proposal: VisitProposal, configuration: NavigatorConfiguration, activity: HotwireActivity): Router.Decision =
        (activity as HotwireHost).decideRoute(proposal, configuration)
}
