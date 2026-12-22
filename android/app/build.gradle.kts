plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The app follows the PC's Mark (core/edition.py). Each CI build adds its run number, so every build that
// GitHub Actions publishes is newer than the last and the app's self-updater can tell (Updater.kt).
val mark = 118
val markName = "Mark CXVIII"
val buildNumber = (project.findProperty("buildNumber") as String?)?.toIntOrNull() ?: 0

// One signing key for every build, so an update always installs over the app already on the phone.
// CI decodes the key from the ANDROID_KEYSTORE_B64 secret into JARVIS_KEYSTORE; on your PC, Android
// Studio keeps using its own debug key (the same key, if you uploaded that one: see README, "Updates").
val keystorePath: String? = System.getenv("JARVIS_KEYSTORE")?.takeIf { file(it).exists() }

android {
    namespace = "app.jarvis.assistant"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.jarvis.assistant"
        minSdk = 29
        targetSdk = 34
        versionCode = mark * 1000 + buildNumber
        versionName = if (buildNumber > 0) "$markName · build $buildNumber" else markName
        // The wake phrase runs in native code, for the phone's own processor only (keeps the download small).
        ndk { abiFilters += "arm64-v8a" }
        // Where the app looks for its own updates: GitHub releases tagged android-<versionCode>.
        buildConfigField("String", "UPDATE_REPO", "\"${project.findProperty("updateRepo") ?: "Yugam2508/Mark-LVII"}\"")
    }

    signingConfigs {
        if (keystorePath != null) create("jarvis") {
            storeFile = file(keystorePath)
            storePassword = System.getenv("JARVIS_KEYSTORE_PASSWORD") ?: "android"
            keyAlias = System.getenv("JARVIS_KEY_ALIAS") ?: "androiddebugkey"
            keyPassword = System.getenv("JARVIS_KEY_PASSWORD") ?: "android"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (keystorePath != null) signingConfig = signingConfigs.getByName("jarvis")
        }
        debug {
            if (keystorePath != null) signingConfig = signingConfigs.getByName("jarvis")
        }
    }
    buildFeatures {
        buildConfig = true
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
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    // "Hey Jarvis" on the phone itself (WakeWord.kt)
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.20.0")

    // Unit tests run on a plain JVM, where Android's org.json is only a stub.
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
}
