package com.pickel.pickarecipe.shortcuts

import com.pickel.pickarecipe.BuildConfig
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The system reads a static shortcut's android:targetPackage as written (a `@string/` reference
 * stays the literal "@2131…", and the launcher's start fails), so each build type has its own
 * res/xml/shortcuts.xml naming its own application id.
 */
class ShortcutsXmlTest {
    private val gradle = File("build.gradle.kts").readText()
    private val applicationId = Regex("""applicationId = "([^"]+)"""").find(gradle)!!.groupValues[1]
    private val target = Regex("""android:targetPackage="([^"]*)"""")

    /** Each build type in build.gradle.kts and its applicationIdSuffix, "" without one. */
    private val buildTypes: Map<String, String> = run {
        val block = gradle.substringAfter("buildTypes {")
        Regex("""\n {8}(\w+) \{(.*?)\n {8}}""", RegexOption.DOT_MATCHES_ALL).findAll(block.substringBefore("\n    }")).associate { match ->
            match.groupValues[1] to (Regex("""applicationIdSuffix = "([^"]*)"""").find(match.groupValues[2])?.groupValues?.get(1) ?: "")
        }
    }

    /** The copy a build type merges: its own source set's, else main's. */
    private fun copy(buildType: String) = File("src/$buildType/res/xml/shortcuts.xml").takeIf { it.isFile } ?: File("src/main/res/xml/shortcuts.xml")

    @Test
    fun everyBuildTypeOpensItsOwnPackage() {
        assertEquals(setOf("debug", "release"), buildTypes.keys)
        for ((buildType, suffix) in buildTypes) {
            val packages = target.findAll(copy(buildType).readText()).map { it.groupValues[1] }.toList()
            assertEquals(buildType, 3, packages.size)
            assertTrue(buildType, packages.all { it == applicationId + suffix })
        }
        assertEquals("debug", BuildConfig.APPLICATION_ID, applicationId + buildTypes.getValue("debug"))
    }

    @Test
    fun theCopiesDifferOnlyInThePackage() {
        val main = File("src/main/res/xml/shortcuts.xml").readText()
        for (buildType in buildTypes.keys) {
            val own = copy(buildType).readText()
            assertEquals(buildType, target.replace(main, "PACKAGE"), target.replace(own, "PACKAGE"))
        }
        File("src").listFiles()!!.filter { File(it, "res/xml/shortcuts.xml").isFile }.forEach {
            assertTrue("${it.name} is no build type", it.name == "main" || it.name in buildTypes)
        }
    }
}
