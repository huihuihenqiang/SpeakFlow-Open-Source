#!/usr/bin/env bash
# Build and verify a self-contained Android APK with the standard Android SDK.
set -euo pipefail
umask 077
module=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME to an Android SDK installation}"
tools="$sdk/build-tools/${BUILD_TOOLS_VERSION:-35.0.0}"
android="$sdk/platforms/android-${COMPILE_SDK:-35}/android.jar"
src="$module/app/src/main"
out="$module/build"
mkdir -p "$out"
stage=$(mktemp -d "$out/stage.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
java_bin="${JAVA_HOME:+$JAVA_HOME/bin/}"
mkdir -p "$stage/gen" "$stage/classes" "$stage/dex"
resources=()
if [[ -d "$src/res" ]]; then
  "$tools/aapt2" compile --dir "$src/res" -o "$stage/res.zip"
  resources+=("$stage/res.zip")
fi
python3 "$module/bundle_web.py" "$stage/web-assets"
assets=(-A "$stage/web-assets")
if [[ -d "$src/assets" ]]; then assets+=(-A "$src/assets"); fi
"$tools/aapt2" link -I "$android" --manifest "$src/AndroidManifest.xml" --java "$stage/gen" \
  -0 mp3 -0 wav -0 m4a -0 mp4 -0 webm --auto-add-overlay "${assets[@]}" -o "$stage/package.apk" "${resources[@]}"
mapfile -d '' files < <(find "$src/java" "$stage/gen" -name '*.java' -type f -print0)
"${java_bin}javac" -source 8 -target 8 -Xlint:-options -encoding UTF-8 -bootclasspath "$tools/core-lambda-stubs.jar:$android" -d "$stage/classes" "${files[@]}"
"${java_bin}jar" cf "$stage/classes.jar" -C "$stage/classes" .
"$tools/d8" --release --min-api 26 --lib "$android" --output "$stage/dex" "$stage/classes.jar"
(cd "$stage/dex" && zip -q -0 "$stage/package.apk" classes*.dex)
"$tools/zipalign" -f -p 4 "$stage/package.apk" "$stage/aligned.apk"
if [[ -n "${SPEAKFLOW_KEYSTORE:-}" ]]; then
  keystore=$SPEAKFLOW_KEYSTORE
  : "${SPEAKFLOW_SIGNING_PASSWORD_FILE:?Provide a private password file}"
  passfile=$SPEAKFLOW_SIGNING_PASSWORD_FILE
  alias_name=${SPEAKFLOW_KEY_ALIAS:-speakflow}
else
  keydir="$module/.signing"
  mkdir -p "$keydir"
  keystore="$keydir/distribution.p12"
  passfile="$keydir/password"
  alias_name=speakflow
  if [[ ! -e "$keystore" ]]; then
    openssl rand -base64 32 > "$passfile"
    "${java_bin}keytool" -genkeypair -keystore "$keystore" -storetype PKCS12 \
      -storepass:file "$passfile" -alias "$alias_name" -keyalg RSA -keysize 3072 \
      -validity 10000 -dname "CN=SpeakFlow Android Distribution"
  fi
fi
"$tools/apksigner" sign --ks "$keystore" --ks-key-alias "$alias_name" --ks-pass "file:$passfile" \
  --v4-signing-enabled false --out "$stage/SpeakFlow.apk" "$stage/aligned.apk"
"$tools/apksigner" verify --verbose --print-certs "$stage/SpeakFlow.apk"
"$tools/zipalign" -c -p 4 "$stage/SpeakFlow.apk"
mv -f "$stage/SpeakFlow.apk" "$out/SpeakFlow.apk"
chmod 644 "$out/SpeakFlow.apk"
echo "Built $out/SpeakFlow.apk"
