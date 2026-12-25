plugins {
    id("org.jetbrains.kotlin.jvm")
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

dependencies {
    implementation("org.bouncycastle:bcprov-jdk18on:1.87")  // scrypt, for the pairing code
    testImplementation("junit:junit:4.13.2")
}

kotlin {
    compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) }
}

// the same list of AI models and country facts as on the computers
tasks.processResources {
    from("../../data/catalog.json", "../../data/countries.json")
}
