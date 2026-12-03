package com.pickel.pickarecipe.more

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Test

class MoreRowsTest {
    private val rows = moreRows("https://recipes.example/home", 34)

    @Test
    fun listsTheRowsInOrder() {
        assertEquals(
            listOf(
                MoreAction.OpenPath("/tasks"),
                MoreAction.OpenPath("/import"),
                MoreAction.OpenPath("/cook-log"),
                MoreAction.OpenPath("/settings"),
                MoreAction.ChangeServer,
                MoreAction.ChooseAppearance,
                MoreAction.ChooseLanguage(perApp = true),
                MoreAction.SignOut,
            ),
            rows.map { it.action },
        )
        assertEquals(listOf("https://recipes.example/home"), rows.mapNotNull { it.server })
    }

    @Test
    fun opensEveryMoreTabRouteInParity() {
        // Gradle runs unit tests from the module directory.
        val parity = File("../../../contracts/parity.yaml").readText()
        val moreRoutes = Regex("""pattern: "([^"]+)", presentation: push, tab: more""").findAll(parity)
            .map { it.groupValues[1] }.toSet()
        assertEquals(moreRoutes, rows.mapNotNull { (it.action as? MoreAction.OpenPath)?.path }.toSet())
    }

    @Test
    fun usesThePerAppLanguagePageFromApi33() {
        fun language(sdk: Int) = moreRows("https://r.example", sdk).firstNotNullOf { it.action as? MoreAction.ChooseLanguage }
        assertEquals(MoreAction.ChooseLanguage(perApp = true), language(33))
        assertEquals(MoreAction.ChooseLanguage(perApp = false), language(32))
    }

    @Test
    fun resolvesAppearance() {
        assertEquals(listOf(true, false), listOf(true, false).map(Appearance.System::isDark))
        assertEquals(listOf(false, false), listOf(true, false).map(Appearance.Light::isDark))
        assertEquals(listOf(true, true), listOf(true, false).map(Appearance.Dark::isDark))
    }
}
