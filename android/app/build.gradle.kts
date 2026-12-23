plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The app follows the PC's Mark: the number in core/edition.py, plus one for each change that is merged but not
// numbered yet (changes/README.md). Nothing to raise here. Each CI build adds its run number, so every build that
// GitHub Actions publishes is newer than the last and the app's self-updater can tell (Updater.kt).
val repo = rootDir.parentFile
val mark = Regex("(?m)^MARK_NUMBER = (\\d+)").find(File(repo, "core/edition.py").readText())!!.groupValues[1].toInt() +
    (File(repo, "changes").listFiles().orEmpty().count { it.extension == "md" && it.name != "README.md" })
val markName = "Mark " + listOf(1000 to "M", 900 to "CM", 500 to "D", 400 to "CD", 100 to "C", 90 to "XC", 50 to "L",
    40 to "XL", 10 to "X", 9 to "IX", 5 to "V", 4 to "IV", 1 to "I").fold(mark to "") { (left, name), (value, sign) ->
    left % value to name + sign.repeat(left / value) }.second
val buildNumber = (project.findProperty("buildNumber") as String?)?.toIntOrNull() ?: 0

// One signing key for every build, so an update always installs over the app already on the phone.
// CI decodes the key from the ANDROID_KEYSTORE_B64 secret into JARVIS_KEYSTORE; on your PC, Android
// Studio keeps using its own debug key (the same key, if you uploaded that one: see README, "Updates").
val keystorePath: String? = System.getenv("JARVIS_KEYSTORE")?.takeIf { file(it).exists() }

val pretendAndroid: Configuration by configurations.creating { isTransitive = false }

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
    // SoloVoiceTest runs the app's own code on a pretend phone (Robolectric). The Android it needs comes through Gradle,
    // so that GitHub's cache keeps it, instead of being fetched again for every build.
    testOptions.unitTests.all {
        it.jvmArgs("--add-opens=java.base/java.io=ALL-UNNAMED")
        it.doFirst {
            (this as Test).systemProperty("robolectric.offline", "true")
            systemProperty("robolectric.dependency.dir", pretendAndroid.singleFile.parent)
        }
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
    testImplementation("org.robolectric:robolectric:4.13")
    pretendAndroid("org.robolectric:android-all-instrumented:14-robolectric-10818077-i6")
}
