// Pure Kotlin/JVM: the API client and the rules, tested on the desktop with no device.
plugins {
    id("org.jetbrains.kotlin.jvm")
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.google.truth:truth:1.4.4")
    testImplementation("org.xerial:sqlite-jdbc:3.46.1.3")
}

tasks.test {
    // android/run test starts a temp bin/todo-server and passes its address in.
    listOf("MTD_TEST_SERVER", "MTD_TEST_TOKEN").forEach { k -> System.getenv(k)?.let { environment(k, it) } }
    testLogging { events("passed", "failed", "skipped"); showStandardStreams = false }
}
