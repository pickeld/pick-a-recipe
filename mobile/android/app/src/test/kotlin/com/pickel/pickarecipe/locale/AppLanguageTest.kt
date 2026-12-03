package com.pickel.pickarecipe.locale

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AppLanguageTest {
    @Test
    fun mapsTagsToTheWebLanguages() {
        assertEquals(AppLanguage.English, AppLanguage.ofTag("en-US"))
        assertEquals(AppLanguage.English, AppLanguage.ofTag("EN_gb"))
        assertEquals(AppLanguage.Hebrew, AppLanguage.ofTag("he-IL"))
        // Android's legacy code for Hebrew.
        assertEquals(AppLanguage.Hebrew, AppLanguage.ofTag("iw"))
        assertNull(AppLanguage.ofTag("fr-FR"))
        assertNull(AppLanguage.ofTag(""))
    }

    @Test
    fun resolvesAsTheResourcesDo() {
        assertEquals(AppLanguage.Hebrew, AppLanguage.resolve("he-IL,en-US"))
        assertEquals(AppLanguage.English, AppLanguage.resolve("en-US,he-IL"))
        // A language without strings is skipped: the next one in the list wins.
        assertEquals(AppLanguage.Hebrew, AppLanguage.resolve("fr-FR,iw-IL"))
        assertEquals(AppLanguage.English, AppLanguage.resolve("fr-FR,de-DE"))
        assertEquals(AppLanguage.English, AppLanguage.resolve(""))
    }

    @Test
    fun matchesTheContractCodes() {
        assertEquals(listOf("en" to "ltr", "he" to "rtl"), AppLanguage.entries.map { it.code to it.dir })
        assertEquals(AppLanguage.Hebrew, AppLanguage.ofCode("he"))
        assertNull(AppLanguage.ofCode("iw"))
        assertNull(AppLanguage.ofCode(null))
    }

    @Test
    fun readsTheStoredChoice() {
        assertEquals(LanguageChoice.System, LanguageChoice.of(""))
        assertEquals(LanguageChoice.English, LanguageChoice.of("en"))
        assertEquals(LanguageChoice.Hebrew, LanguageChoice.of("iw-IL,en"))
        assertEquals(LanguageChoice.System, LanguageChoice.of("fr"))
        assertEquals(listOf("", "en", "he"), LanguageChoice.entries.map { it.tag })
    }
}
