// The watch app (design-v3 section 5): speak a task from the watch face. Same applicationId and signing key
// as :mobile (the Wearable Data Layer needs both). Plain Views, no Compose: small, fast on the watch.
plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.magictodo.wear"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.magictodo"
        minSdk = 30
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }
    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation(project(":core"))
    implementation("com.google.android.gms:play-services-wearable:18.2.0")
    // Tile and complication; versions as in devtools/wear/noisedose (they run on this watch).
    implementation("androidx.wear.protolayout:protolayout:1.3.0")
    implementation("androidx.wear.tiles:tiles:1.5.0")
    implementation("androidx.wear.watchface:watchface-complications-data-source:1.2.1")
    implementation("androidx.wear:wear-remote-interactions:1.1.0")
    implementation("com.google.guava:guava:33.0.0-android")
}
