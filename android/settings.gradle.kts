// MCOS AI (Local AI) for Android. ":core" is everything without a screen in plain Kotlin (tested on a
// computer against the real home PC code); ":app" is the Android app around it.
// Only the core (no Android SDK needed): gradle -p android -PcoreOnly :core:test
val coreOnly = providers.gradleProperty("coreOnly").isPresent
// Google's copy of Maven Central comes first: Maven Central itself sometimes refuses CI
// runners ("429 Too Many Requests").
pluginManagement {
    repositories {
        if (!providers.gradleProperty("coreOnly").isPresent) google()
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        gradlePluginPortal()
    }
    plugins {
        id("com.android.application") version "8.7.3"
        id("org.jetbrains.kotlin.android") version "2.1.0"
        id("org.jetbrains.kotlin.jvm") version "2.1.0"
        id("org.jetbrains.kotlin.plugin.compose") version "2.1.0"
    }
}
dependencyResolutionManagement {
    repositories {
        if (!coreOnly) google()
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
    }
}
rootProject.name = "mcos-local-ai-android"
include(":core")
if (!coreOnly) include(":app")
