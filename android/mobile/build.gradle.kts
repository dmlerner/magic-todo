plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")   // Glance widgets are Compose
}

android {
    namespace = "com.magictodo"
    compileSdk = 35

    defaultConfig {
        // Same applicationId and signing key on phone and watch: the Wearable Data Layer needs both.
        applicationId = "com.magictodo"
        minSdk = 30
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }

    buildTypes {
        release {
            // Signed with the debug keystore via android.injected.signing.* in gradle.properties.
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
    buildFeatures {
        compose = true
    }
}

dependencies {
    implementation(project(":core"))
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.webkit:webkit:1.11.0")
    implementation("androidx.work:work-runtime-ktx:2.9.1")
    implementation("androidx.compose.ui:ui:1.6.8")
    implementation("androidx.glance:glance-appwidget:1.1.0")
    implementation("com.google.android.gms:play-services-wearable:18.2.0")   // watch captures arrive over the Data Layer
}
