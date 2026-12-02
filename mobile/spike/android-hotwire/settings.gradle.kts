// P1-0 navigator spike, variant A (Hotwire Native Android 1.4.1). Never merged.
// Contract: mobile/spike/README.md.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "par-spike-android-hotwire"
include(":app")
