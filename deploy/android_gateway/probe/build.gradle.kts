plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.2.21"
}
android {
    namespace = "org.aitrading.gateway.securityprobe"
    compileSdk = 36
    defaultConfig {
        applicationId = "org.aitrading.gateway.securityprobe"
        minSdk = 23
        targetSdk = 36
        versionCode = 13
        versionName = "0.13-prototype"
    }
    sourceSets.getByName("main").java.srcDir("../shared/src/main/java")
    sourceSets.getByName("test").java.srcDir("../shared/src/test/java")
    buildTypes {
        release {
            isMinifyEnabled = false
            isDebuggable = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}
dependencies { testImplementation("junit:junit:4.13.2") }
