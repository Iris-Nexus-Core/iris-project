# Owned-app capture: OwnedAppCaptureSource.windows and OwnedAppCaptureSource.android

Built November 27, 2026, about 5:48 to 6:05 PM MST, voice call 7af6abd8. STAGED. Nothing is installed on the PC or
on any phone, and nothing here is running. Doc: `ai-memory/topics/Audio_Cortex_Owned_Apps.md`.
Protocol and reconciliation notes: `PROTOCOL_ASSUMPTIONS.md`.

| Path | What |
|---|---|
| `windows/` | Windows app (Python 3.13): `iris_capture_app.py`, package `iris_capture/`, installer, hooks, offline wheels |
| `android/` | Android Studio/Gradle project (Kotlin, AGP 8.5.2, minSdk 29, targetSdk 34) |
| `box/owned_app_ingest.py` | Box-side ingest + `OwnedAppCaptureSource.windows/.android` (imports the sibling's protocol code) |
| `tests/test_owned_apps.py` | 15 Python tests, synthetic audio only |
| `android/app/src/test/` | 6 JVM unit tests (wire format, clock, framer) |
| `artifacts/IrisCapture-windows-0.1.0.zip` | Windows staging bundle |
| `artifacts/IrisCapture-android-0.1.0-debug.apk` | Debug APK (debug-signed) |

Run the tests:
```
cd /workspace/iris/jobs/audio-cortex/owned-apps
/workspace/iris/jobs/audio-enrich/.venv/bin/python -B -m unittest discover -s tests -v
cd android && JAVA_HOME=/workspace/android-toolchain/jdk17 ./gradlew --no-daemon testDebugUnitTest assembleDebug
```
Toolchain (JDK 17, Android SDK 34, Gradle 8.7) is in `/workspace/android-toolchain/` (`setup.sh` rebuilds it).
