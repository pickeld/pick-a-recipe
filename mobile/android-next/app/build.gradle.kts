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

// Release builds take both from the tag through scripts/version_code.py; never
// derive them a second way here.
val versionCodeProp = providers.gradleProperty("versionCode").orNull
val versionNameProp = providers.gradleProperty("versionName").orNull
if ((versionCodeProp == null) != (versionNameProp == null)) {
    throw GradleException("Pass -PversionCode and -PversionName together, or neither")
}
val parsedVersionCode = versionCodeProp?.let { raw ->
    raw.toIntOrNull()?.takeIf { it in 1..2_100_000_000 }
        ?: throw GradleException("versionCode must be an integer from 1 to 2100000000")
}
if (versionNameProp != null && versionNameProp.isBlank()) {
    throw GradleException("versionName must not be blank")
}

val keyPropertiesFile = rootProject.file("key.properties")
val keyProperties = Properties().apply {
    if (keyPropertiesFile.isFile) keyPropertiesFile.inputStream().use { load(it) }
}
val keystoreFile = keyProperties.getProperty("storeFile")?.takeIf { it.isNotBlank() }?.let { file(it) }
val missingReleaseInputs = buildList {
    if (parsedVersionCode == null) addAll(listOf("versionCode", "versionName"))
    if (!keyPropertiesFile.isFile) {
        add("key.properties")
    } else {
        listOf("storeFile", "storePassword", "keyAlias", "keyPassword")
            .filter { keyProperties.getProperty(it).isNullOrBlank() }
            .forEach { add("key.properties:$it") }
        if (keystoreFile != null && !keystoreFile.isFile) add("key.properties:storeFile (no such file)")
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
    buildToolsVersion = "37.0.0"

    defaultConfig {
        applicationId = "com.pickel.pickarecipe"
        minSdk = 29
        // Pinned until the app is tested against API 37 behaviour changes.
        //noinspection OldTargetApi
        targetSdk = 36
        versionCode = parsedVersionCode ?: 1
        versionName = versionNameProp ?: "0.0.0-dev"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    signingConfigs {
        if (missingReleaseInputs.none { it.startsWith("key.properties") }) {
            create("release") {
                storeFile = keystoreFile
                storePassword = keyProperties.getProperty("storePassword")
                keyAlias = keyProperties.getProperty("keyAlias")
                keyPassword = keyProperties.getProperty("keyPassword")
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
    }

    androidResources {
        generateLocaleConfig = true
        localeFilters += listOf("en", "iw")
    }

    // URL vectors and the handshake fixture run on the JVM and on a device, whose
    // regex engine and URI classes differ from the JVM's.
    sourceSets {
        named("test") {
            kotlin.directories.add("src/sharedTest/kotlin")
            resources.directories.add("src/sharedTest/resources")
        }
        named("androidTest") {
            kotlin.directories.add("src/sharedTest/kotlin")
            resources.directories.add("src/sharedTest/resources")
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
        disable += setOf("NewerVersionAvailable", "GradleDependency", "AndroidGradlePluginVersion")
    }
}

androidComponents {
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
    implementation(libs.androidx.splashscreen)
    implementation(libs.material)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.androidx.webkit)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.okhttp)
    testImplementation(libs.junit)
    testImplementation(libs.mockwebserver)
    testImplementation(libs.kotlinx.coroutines.test)
    androidTestImplementation(libs.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.junit)
}
