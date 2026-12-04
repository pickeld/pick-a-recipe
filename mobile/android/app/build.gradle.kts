import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.Certificate
import java.util.Properties
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

val compileSdkMatch = providers.gradleProperty("par.compileSdk").orNull
    ?.let { Regex("""(\d+)(?:\.(\d+))?""").matchEntire(it) }
    ?: throw GradleException("par.compileSdk in gradle.properties must look like 37.1 or 36")
val compileApi = compileSdkMatch.groupValues[1].toInt()
val compileMinor = compileSdkMatch.groupValues[2].toIntOrNull()
val buildTools = providers.gradleProperty("par.buildTools").orNull
    ?.takeIf { Regex("""\d+\.\d+\.\d+""").matches(it) }
    ?: throw GradleException("par.buildTools in gradle.properties must look like 37.0.0")

// Release builds take both from the tag through scripts/version_code.py; never
// derive them a second way here.
val versionCodeProp = providers.gradleProperty("versionCode").orNull
val versionNameProp = providers.gradleProperty("versionName").orNull
if ((versionCodeProp == null) != (versionNameProp == null)) {
    throw GradleException("Pass -PversionCode and -PversionName together, or neither")
}
val parsedVersionCode = versionCodeProp?.let { raw ->
    // Digits only: toIntOrNull alone would take "+5" or "-0".
    raw.takeIf { Regex("^[1-9][0-9]{0,9}$").matches(it) }?.toIntOrNull()?.takeIf { it in 1..2_100_000_000 }
        ?: throw GradleException("versionCode must be an integer from 1 to 2100000000")
}
if (versionNameProp != null && versionNameProp.isBlank()) {
    throw GradleException("versionName must not be blank")
}

// P2-9: FCM from build-time values instead of google-services.json, so a build without them
// compiles and runs with FCM off. All four or none; none of them is a secret, but CI keeps them
// in secrets anyway. See README.md ("Push").
val firebaseFormats = mapOf(
    "appId" to Regex("""1:\d{1,20}:android:[0-9a-f]{1,64}"""),
    "apiKey" to Regex("""[A-Za-z0-9_-]{20,64}"""),
    "projectId" to Regex("""[a-z][a-z0-9-]{4,29}"""),
    "senderId" to Regex("""\d{1,20}"""),
)
val firebase = firebaseFormats.mapValues { (name, format) ->
    providers.gradleProperty("par.firebase.$name").orNull?.trim()?.takeIf { it.isNotEmpty() }?.also {
        if (!format.matches(it)) throw GradleException("par.firebase.$name is not a valid value")
    }.orEmpty()
}
if (firebase.values.any(String::isEmpty) && firebase.values.any(String::isNotEmpty)) {
    throw GradleException("Pass all of par.firebase.appId, apiKey, projectId and senderId, or none")
}
// The relay paired with that Firebase project; the app uses it only when the server lists it.
val pushRelayOrigin = providers.gradleProperty("par.push.relayOrigin").orNull?.trim() ?: "https://push.pickel.me"
if (pushRelayOrigin.isNotEmpty() && !Regex("""https://[a-z0-9.-]+""").matches(pushRelayOrigin)) {
    throw GradleException("par.push.relayOrigin must be https://<host>, with no port or path, or empty")
}

/** The certificate of [alias] in [file], or null if it cannot be read. */
fun signerCertificate(file: File, password: String, alias: String): Certificate? = runCatching {
    val store = KeyStore.getInstance(KeyStore.getDefaultType())
    file.inputStream().use { store.load(it, password.toCharArray()) }
    store.getCertificate(alias)
}.getOrNull()

fun sha256(bytes: ByteArray): String =
    MessageDigest.getInstance("SHA-256").digest(bytes).joinToString(":") { "%02X".format(it) }

// The two pinned signing certificates (public). The Play AAB is signed with
// the upload key; the GitHub APK with the app signing key, which Play App
// Signing also uses, so the two installs update each other. Never swap them.
val uploadCertSha256 = "F3:80:A3:D1:25:43:01:0F:37:9A:40:16:56:A6:DD:20:92:B4:22:D3:86:38:1F:7C:14:BB:00:6A:1E:41:3A:C3"
val appSigningCertSha256 = "6B:F7:F4:A5:22:33:A0:8D:5F:DE:B9:ED:79:A1:46:F5:1B:AF:14:BB:C0:90:BC:AB:B0:36:BB:9D:8C:6B:38:06"
val pinnedCertSha256 = mapOf("apk" to appSigningCertSha256, "upload" to uploadCertSha256)

// P1-11: -Ppar.signingKey picks the key set in key.properties: `apk` (the
// GitHub APK, ANDROID_KEYSTORE_*) or `upload` (the Play AAB, PLAY_UPLOAD_*).
// No default, so a lane can never get the other lane's key.
val signingKey = providers.gradleProperty("par.signingKey").orNull?.takeIf { it == "apk" || it == "upload" }
val keyPropertiesFile = rootProject.file("key.properties")
val keyProperties = Properties().apply {
    if (keyPropertiesFile.isFile) keyPropertiesFile.inputStream().use { load(it) }
}

/** [name] of the chosen key set; the upload key is PKCS12 with one password. */
fun keyProperty(name: String): String? {
    val value = signingKey?.let { keyProperties.getProperty("$it.$name") }?.takeIf { it.isNotBlank() }
    return if (value == null && signingKey == "upload" && name == "keyPassword") keyProperty("storePassword") else value
}
val keystoreFile = keyProperty("storeFile")?.let { file(it) }
val debugKeystore = file("debug.keystore")
val missingReleaseInputs = buildList {
    if (parsedVersionCode == null) addAll(listOf("versionCode", "versionName"))
    if (signingKey == null) {
        add("par.signingKey")
    } else if (!keyPropertiesFile.isFile) {
        add("key.properties")
    } else {
        listOf("storeFile", "storePassword", "keyAlias", "keyPassword")
            .filter { keyProperty(it) == null }
            .forEach { add("key.properties:$signingKey.$it") }
        if (keystoreFile != null && !keystoreFile.isFile) add("key.properties:$signingKey.storeFile (no such file)")
        if (keystoreFile != null && keystoreFile.isFile) {
            // Compare the signer, not the path: a renamed copy of the public
            // debug keystore must not sign a release.
            val cert = signerCertificate(keystoreFile, keyProperty("storePassword").orEmpty(), keyProperty("keyAlias").orEmpty())
            when {
                cert == null -> add("key.properties:$signingKey (keystore cannot be opened, or keyAlias not found)")
                cert.publicKey.encoded.contentEquals(
                    signerCertificate(debugKeystore, "android", "androiddebugkey")?.publicKey?.encoded,
                ) -> add("key.properties:$signingKey.storeFile (signs with the public debug key)")
                sha256(cert.encoded) != pinnedCertSha256.getValue(signingKey) ->
                    add("key.properties:$signingKey.storeFile (not the ${if (signingKey == "apk") "app signing" else "Play upload"} key)")
            }
        }
    }
}

// Names what is missing, never the values.
val verifyReleaseInputs = tasks.register("verifyReleaseInputs") {
    val missing = missingReleaseInputs
    doLast {
        if (missing.isNotEmpty()) {
            throw GradleException("Release build is missing: ${missing.joinToString()}. See README.md.")
        }
    }
}

android {
    namespace = "com.pickel.pickarecipe"
    compileSdk {
        version = release(compileApi) { if (compileMinor != null) minorApiLevel = compileMinor }
    }
    buildToolsVersion = buildTools

    defaultConfig {
        applicationId = "com.pickel.pickarecipe"
        minSdk = 29
        // Pinned until the app is tested against API 37 behaviour changes.
        //noinspection OldTargetApi
        targetSdk = 36
        versionCode = parsedVersionCode ?: 1
        versionName = versionNameProp ?: "0.0.0-dev"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "FIREBASE_APP_ID", "\"${firebase.getValue("appId")}\"")
        buildConfigField("String", "FIREBASE_API_KEY", "\"${firebase.getValue("apiKey")}\"")
        buildConfigField("String", "FIREBASE_PROJECT_ID", "\"${firebase.getValue("projectId")}\"")
        buildConfigField("String", "FIREBASE_SENDER_ID", "\"${firebase.getValue("senderId")}\"")
        buildConfigField("String", "PUSH_RELAY_ORIGIN", "\"$pushRelayOrigin\"")
    }

    signingConfigs {
        // Public, debug-only key committed so every CI debug APK updates the
        // last one in place. verifyReleaseInputs refuses it for release.
        getByName("debug") {
            storeFile = debugKeystore
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
        if (signingKey != null && missingReleaseInputs.none { it.startsWith("key.properties") }) {
            create("release") {
                storeFile = keystoreFile
                storePassword = keyProperty("storePassword")
                keyAlias = keyProperty("keyAlias")
                keyPassword = keyProperty("keyPassword")
            }
        }
    }

    buildTypes {
        debug {
            applicationIdSuffix = ".debug"
        }
        release {
            isMinifyEnabled = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
        resValues = true // shortcut_package
    }

    androidResources {
        generateLocaleConfig = true
        localeFilters += listOf("en", "iw")
    }

    // URL vectors, the handshake fixture and the callback vectors run on the JVM
    // and on a device, whose regex engine and URI classes differ from the JVM's;
    // other contract fixtures only on the JVM. They are read where the server's
    // tests read them, never copied.
    val contractFixtures = rootProject.file("../../contracts/fixtures").absolutePath
    sourceSets {
        named("test") {
            kotlin.directories.add("src/sharedTest/kotlin")
            resources.directories.add(contractFixtures)
        }
        named("androidTest") {
            kotlin.directories.add("src/sharedTest/kotlin")
            resources.directories.add(contractFixtures)
        }
    }

    // android.util.Log in LaunchViewModel returns defaults instead of throwing on the JVM.
    testOptions { unitTests.isReturnDefaultValues = true }

    lint {
        abortOnError = true
        warningsAsErrors = true
        checkReleaseBuilds = false
        // These compare pins with whatever upstream published today, so a
        // release elsewhere would fail an unchanged build. Pins move on purpose.
        // Reported, but never fail the build.
        informational += setOf("NewerVersionAvailable", "GradleDependency", "AndroidGradlePluginVersion")
    }
}

androidComponents {
    // res/xml/shortcuts.xml names the package its intents open, which differs per build type.
    onVariants { variant ->
        variant.resValues.put(
            variant.makeResValueKey("string", "shortcut_package"),
            variant.applicationId.map { com.android.build.api.variant.ResValue(it, "The package launcher shortcuts open") },
        )
    }
    onVariants(selector().withBuildType("release")) { variant ->
        variant.lifecycleTasks.registerPreBuild(verifyReleaseInputs)
    }
}

kotlin {
    compilerOptions {
        jvmTarget = JvmTarget.JVM_17
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.appcompat) // P1-9: per-app language below API 33
    implementation(libs.androidx.fragment)
    implementation(libs.androidx.splashscreen)
    implementation(libs.material)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.androidx.webkit)
    implementation(libs.androidx.browser)
    implementation(libs.androidx.swiperefreshlayout)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.okhttp)
    implementation(libs.firebase.messaging) // P2-9
    implementation(libs.unifiedpush.connector) // P2-9
    testImplementation(libs.junit)
    testImplementation(libs.mockwebserver)
    testImplementation(libs.kotlinx.coroutines.test)
    androidTestImplementation(libs.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.junit)
}

// Home-screen widgets (Glance).
dependencies {
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.glance.material3)
    implementation(libs.androidx.work.runtime.ktx) // the plan widget's refresh
    testImplementation(libs.androidx.glance.appwidget.testing)
}
