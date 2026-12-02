plugins {
    alias(libs.plugins.android.application) apply false
    // Declared here so the root classpath resolves KGP to the catalog's Kotlin
    // pin instead of the older one AGP's built-in Kotlin brings on its own.
    alias(libs.plugins.kotlin.compose) apply false
    alias(libs.plugins.kotlin.serialization) apply false
}
