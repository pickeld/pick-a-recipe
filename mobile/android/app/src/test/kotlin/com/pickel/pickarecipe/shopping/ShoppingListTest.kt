package com.pickel.pickarecipe.shopping

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test

/** The P2-12 fixture the server's tests/test_shopping_contract.py checks the real reply against. */
fun shoppingFixture(): String = ShoppingList::class.java.classLoader!!.getResource("shopping.v1.json")!!.readText()

class ShoppingListTest {
    @Test
    fun parsesTheContractFixture() {
        val list = parseShoppingList(shoppingFixture())!!
        assertEquals(1L, list.listId)
        assertEquals("produce", list.groups.single().aisle)
        val tomatoes = list.groups.single().items.single()
        assertEquals(ShoppingItem(11, "SYNTHETIC tomatoes", 2.5, "kg", "produce", note = "SYNTHETIC ripe",
            sources = listOf(ShoppingSource("SYNTHETIC soup"))), tomatoes)
        assertEquals(null, list.checked.single().quantity)
        assertEquals(true, list.checked.single().checked)
        assertEquals(1.0, list.excluded.single().quantity)
        assertEquals("other", list.aisles.last())
    }

    @Test
    fun ignoresKeysItDoesNotKnow() {
        val root = Json.parseToJsonElement(shoppingFixture()).jsonObject
        val added = JsonObject(root + ("future_key" to JsonPrimitive("x")))
        assertEquals(parseShoppingList(shoppingFixture()), parseShoppingList(added.toString()))
    }

    @Test
    fun refusesWhatIsNotAShoppingReply() {
        assertNull(parseShoppingList("{}"))
        assertNull(parseShoppingList("[]"))
        assertNull(parseShoppingList("<html>"))
        assertNull(parseShoppingList(shoppingFixture().replace("\"list_id\"", "\"list\"")))
    }
}

class HttpShoppingRemoteTest {
    private val server = MockWebServer()
    private val remote = HttpShoppingRemote({ OkHttpClient() }, "PickARecipeApp/7 (android; bridge 4)")
    private val base get() = server.url("/recipes").toString().removeSuffix("/")

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    private fun enqueue(code: Int, body: String) = server.enqueue(MockResponse.Builder().code(code).body(body).build())

    @Test
    fun fetchesTheDefaultListUnderTheSubpath() {
        enqueue(200, shoppingFixture())
        assertEquals(Remote.Ok(parseShoppingList(shoppingFixture())!!), runBlocking { remote.list(base) })
        val request = server.takeRequest()
        assertEquals("/recipes/api/kitchen/shopping", request.url.encodedPath)
        assertNull(request.url.query)
        assertEquals("PickARecipeApp/7 (android; bridge 4)", request.headers["User-Agent"])
    }

    @Test
    fun mapsStatusAndMalformedReplies() {
        enqueue(401, "{}")
        assertEquals(Remote.Rejected(401), runBlocking { remote.list(base) })
        enqueue(200, "{\"groups\": []}")
        assertEquals(Remote.Failed, runBlocking { remote.list(base) })
    }

    @Test
    fun readsTheAccountId() {
        enqueue(200, "{\"username\": \"u\", \"is_admin\": false, \"account_id\": \"SYNTHETIC-account\"}")
        assertEquals(Remote.Ok("SYNTHETIC-account"), runBlocking { remote.account(base) })
        assertEquals("/recipes/api/mobile/me", server.takeRequest().url.encodedPath)
        // A server older than P2-12 sends none.
        enqueue(200, "{\"username\": \"u\", \"is_admin\": false}")
        assertEquals(Remote.Ok(null), runBlocking { remote.account(base) })
        enqueue(200, "{\"account_id\": 7}")
        assertEquals(Remote.Failed, runBlocking { remote.account(base) })
        enqueue(503, "")
        assertEquals(Remote.Rejected(503), runBlocking { remote.account(base) })
    }

    @Test
    fun aCheckOffIsTheWebsPatchWithItsTimestamp() {
        server.enqueue(MockResponse.Builder().code(200).body("{}").build())
        assertEquals(Remote.Ok(Unit), runBlocking { remote.setChecked(base, QueuedToggle(12, true, "2026-12-03T09:00:00.123Z")) })
        val request = server.takeRequest()
        assertEquals("PATCH", request.method)
        assertEquals("/recipes/api/kitchen/shopping/items/12", request.url.encodedPath)
        assertEquals(Json.parseToJsonElement("{\"checked\":true,\"client_ts\":\"2026-12-03T09:00:00.123Z\"}"),
            Json.parseToJsonElement(request.body!!.utf8()))
        server.enqueue(MockResponse.Builder().code(404).body("{}").build())
        assertEquals(Remote.Rejected(404), runBlocking { remote.setChecked(base, QueuedToggle(13, false, "x")) })
    }
}
