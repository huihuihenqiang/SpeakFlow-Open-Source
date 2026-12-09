# 构建 Android 安装包

需要 Bash、Python 3、JDK 17 或 21、zip、OpenSSL，以及 Android SDK Platform 35 和 Build-Tools 35.0.0。应用最低系统版本为 Android 8.0（API 26）。

在仓库根目录运行下列命令。请将环境变量改成本机安装路径。

```sh
export JAVA_HOME=/path/to/jdk
export ANDROID_HOME=/path/to/Android/Sdk
"$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" "platforms;android-35" "build-tools;35.0.0" "platform-tools"
./mobile/build.sh
```

安装包位于 `mobile/build/SpeakFlow.apk`。脚本编译 Java 源码和 Android 资源，生成 DEX，完成 zipalign 并验证 APK 签名。连接已开启 USB 调试的手机后，可运行：

```sh
"$ANDROID_HOME/platform-tools/adb" install -r mobile/build/SpeakFlow.apk
```

## 首页与默认连接

脚本将此 checkout 的 `web/` 公共前端资源一起打入 APK 并为静态 URL 加上版本路径。安装包使用本机资源打开界面，账号 API 和 GPT-Live 仍使用所配置服务器的 HTTPS origin。服务器端功能更新后需确保与 APK 兼容，界面更新需重新构建 APK。

默认公开构建没有预设服务器。若向特定用户分发，可在该次构建的环境中提供一个不含用户名、密码和路径的 HTTPS origin，例如：

```sh
SPEAKFLOW_DEFAULT_ORIGIN=https://speaking.example.com ./mobile/build.sh
```

对使用旧版本隐式默认地址的安装，私有升级构建应传入此前的同一 origin，登录 Cookie 才会沿用。已手动设置过地址的安装继续使用保存的地址。设备第一次采用预设地址以后也会记住该地址，便于未来升级。

## 持续发布

默认签名密钥和口令只在首次构建时生成，保存在 `mobile/.signing/`。备份该目录以便给相同应用发布覆盖更新。源码包和安装包都不会包含私钥。使用现有发布证书时，将 `SPEAKFLOW_KEYSTORE` 设为密钥库路径，`SPEAKFLOW_SIGNING_PASSWORD_FILE` 设为私密口令文件路径，`SPEAKFLOW_KEY_ALIAS` 设为签名别名。此脚本按密钥与密钥库使用同一口令配置。每次分发新版本请递增清单中的 `android:versionCode`。
