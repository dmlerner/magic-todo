// Versions copied from devtools/wear/noisedose (builds and deploys to this phone and watch today).
plugins {
    id("com.android.application") version "8.6.1" apply false
    id("com.android.library") version "8.6.1" apply false
    id("org.jetbrains.kotlin.android") version "2.0.20" apply false
    id("org.jetbrains.kotlin.jvm") version "2.0.20" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.20" apply false
}

// Nothing generated may land in the Drive folder (Insync syncs it): android/run passes
// -PbuildRoot=~/.local/share/magic-todo/android-build; every module builds under it.
val buildRoot = providers.gradleProperty("buildRoot").orNull
    ?: error("Run Gradle through android/run (it sets -PbuildRoot outside Google Drive).")
allprojects {
    layout.buildDirectory.set(file(buildRoot).resolve("out/" + path.removePrefix(":").ifEmpty { "root" }))
}
