[app]
title = Crypto Pump Hunter Pro
package.name = cryptopumphunter
package.domain = com.cryptopumphunter
source.dir = .
source.include_exts = py,proto,json,kv,png,jpg
version = 1.0.0
requirements = python3,kivy,websocket-client,protobuf,charset-normalizer==2.1.1
orientation = portrait
fullscreen = 0
android.permissions = INTERNET
android.api = 35
android.minapi = 24
android.ndk_api = 24
android.archs = arm64-v8a
android.accept_sdk_license = True

[buildozer]
log_level = 2
warn_on_root = 1
