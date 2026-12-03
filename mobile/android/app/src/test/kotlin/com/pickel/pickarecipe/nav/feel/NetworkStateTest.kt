package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NetworkStateTest {
    @Test
    fun aDefaultNetworkWithInternetIsOnline() {
        assertFalse(NetworkState.offlineFor(hasNetwork = true, hasInternet = true))
    }

    @Test
    fun noDefaultNetworkIsOffline() {
        assertTrue(NetworkState.offlineFor(hasNetwork = false, hasInternet = false))
        assertTrue(NetworkState.offlineFor(hasNetwork = false, hasInternet = true))
    }

    @Test
    fun aNetworkWithoutCapabilitiesOrInternetIsOffline() {
        // getNetworkCapabilities returned null: the network is already going away.
        assertTrue(NetworkState.offlineFor(hasNetwork = true, hasInternet = false))
    }
}
