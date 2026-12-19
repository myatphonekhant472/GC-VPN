#!/bin/sh
# Reports whether this machine can build the GC VPN Android APK.
# Upstream Hiddify 6.1.0 requires Flutter ^3.50.3 (pubspec.yaml),
# a JDK, and the Android SDK; `make android-prepare` then downloads
# the hiddify-core native libraries.
for c in git flutter dart java gradle adb sdkmanager make curl tar; do
  printf '%-12s ' "$c"
  command -v "$c" || echo MISSING
done
flutter --version 2>/dev/null | head -1
java -version 2>&1 | head -1
