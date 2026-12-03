package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FileRulesTest {
    private fun route(vararg accept: String, multiple: Boolean = false, capture: Boolean = false) =
        FileRules.chooserRoute(arrayOf(*accept), multiple, capture)

    private val pkg = "com.pickel.pickarecipe"

    private fun picked(uri: String) = PickedUri(
        uri,
        uri.substringBefore(':', "").ifEmpty { null },
        uri.substringAfter("://", "").substringBefore('/').ifEmpty { null },
    )

    @Test
    fun theWebsInputsRouteAsIntended() {
        // recipe-page and import-page photos
        assertEquals(ChooserRoute.Photos(multiple = false), route("image/*"))
        assertEquals(ChooserRoute.Photos(multiple = true), route("image/*", multiple = true))
        // import-page file: .paprikarecipes has no MIME type, so any file stays pickable
        assertEquals(
            ChooserRoute.Documents(listOf("*/*"), multiple = false),
            route(".paprikarecipes,.paprikarecipe,.pdf,.json,application/pdf,application/json"),
        )
        // settings-page cookies and settings import
        assertEquals(ChooserRoute.Documents(listOf("text/plain"), multiple = false), route(".txt"))
        assertEquals(ChooserRoute.Documents(listOf("application/json"), multiple = false), route(".json"))
    }

    @Test
    fun imageExtensionsAndCaptureGoToPhotosOrCamera() {
        assertEquals(ChooserRoute.Photos(multiple = false), route(".jpg", "image/png"))
        assertEquals(ChooserRoute.Camera, route("image/*", capture = true))
        assertEquals(ChooserRoute.Photos(multiple = true), route("image/*", multiple = true, capture = true))
        assertEquals(ChooserRoute.Documents(listOf("image/*", "video/*"), multiple = false), route("image/*", "video/*"))
    }

    @Test
    fun emptyOrWildcardAcceptOpensAnyFile() {
        assertEquals(ChooserRoute.Documents(listOf("*/*"), multiple = false), FileRules.chooserRoute(null, false, false))
        assertEquals(ChooserRoute.Documents(listOf("*/*"), multiple = true), route("", multiple = true))
        assertEquals(ChooserRoute.Documents(listOf("*/*"), multiple = false), route("*/*", "application/pdf"))
        assertEquals(ChooserRoute.Documents(listOf("application/pdf"), multiple = false), route(" APPLICATION/PDF ", ".PDF"))
    }

    @Test
    fun platformMimeLookupFillsTheGaps() {
        val route = FileRules.chooserRoute(arrayOf(".odt"), false, false) { if (it == "odt") "application/vnd.oasis.opendocument.text" else null }
        assertEquals(ChooserRoute.Documents(listOf("application/vnd.oasis.opendocument.text"), multiple = false), route)
    }

    @Test
    fun pickedUrisMustBeOtherAppsContent() {
        fun allowed(uri: String) = picked(uri).let { FileRules.pickedUriAllowed(it.scheme, it.authority, pkg) }
        assertTrue(allowed("content://media/picker/0/com.android.providers.media.photopicker/media/1"))
        assertTrue(allowed("content://com.android.providers.downloads.documents/document/5"))
        // The FileProvider's own camera URI too: only the one a request minted passes, apart from this rule.
        assertFalse(allowed("content://$pkg.files/camera/photo1.jpg"))
        assertFalse(allowed("content://$pkg.androidx-startup/x"))
        assertFalse(allowed("content://$pkg/x"))
        assertFalse(allowed("content://0@$pkg.files/camera/photo1.jpg"))
        assertFalse(allowed("content://COM.PICKEL.PICKARECIPE.FILES/x"))
        assertFalse(allowed("file:///data/data/$pkg/shared_prefs/session.xml"))
        assertFalse(allowed("https://example.com/a.jpg"))
        assertFalse(allowed("content:///x"))
    }

    @Test
    fun onlyAResultThatGrantsReadHandsUrisOver() {
        val read = 1 // Intent.FLAG_GRANT_READ_URI_PERMISSION
        val persistable = 0x40 // Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
        val photo = "content://media/picker/0/com.android.providers.media.photopicker/media/1"
        val doc = "content://com.android.providers.downloads.documents/document/5"
        val uris = listOf(picked(photo), picked(doc), picked(photo))
        assertEquals(listOf(photo, doc), FileRules.acceptedPicks(ok = true, flags = read or persistable, picked = uris, packageName = pkg))
        // Readable through an earlier grant, or a provider without permissions: still not this result's consent.
        assertEquals(emptyList<String>(), FileRules.acceptedPicks(ok = true, flags = persistable, picked = uris, packageName = pkg))
        assertEquals(emptyList<String>(), FileRules.acceptedPicks(ok = false, flags = read, picked = uris, packageName = pkg))
        val own = listOf(picked("content://$pkg.files/camera/photo1.jpg"), picked("file:///sdcard/a.jpg"), picked(doc))
        assertEquals(listOf(doc), FileRules.acceptedPicks(ok = true, flags = read, picked = own, packageName = pkg))
    }

    @Test
    fun capturesStayWhileTheirDocumentIsCurrent() {
        var now = 0L
        var current = true
        val captures = KeptCaptures<String>({ now }, maxAgeMs = 60_000)
        captures.keep("photo1.jpg") { current }
        captures.keep("photo2.jpg") { true }
        now += 30_000
        assertEquals(emptyList<String>(), captures.expired())
        // The page that got photo1 navigated: nothing can upload it any more.
        current = false
        assertEquals(listOf("photo1.jpg"), captures.expired())
        assertEquals(emptyList<String>(), captures.expired())
        now += 30_000
        assertEquals(listOf("photo2.jpg"), captures.expired())
        // Teardown: the owner's documents are gone.
        captures.keep("photo3.jpg") { true }
        assertEquals(listOf("photo3.jpg"), captures.clear())
        assertEquals(emptyList<String>(), captures.expired())
    }
}
