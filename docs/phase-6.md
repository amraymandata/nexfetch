# Social DX — Phase 6: Cross-Platform Packaging, Mobile Feasibility & Web Compatibility Assessment

## 1. Executive Summary

Phase 6 prepares **Social DX** for multi-platform distribution across Desktop (Windows, Linux, macOS), Mobile (Android, iOS feasibility), and Web browsers, implementing safe remote/browser media delivery (`GET /api/v1/downloads/{id}/file`), standalone backend packaging ([entry_point.py](file:///d:/AmrAyman/projectx/backend/packaging/entry_point.py), [socialdx_backend.spec](file:///d:/AmrAyman/projectx/backend/packaging/socialdx_backend.spec)), platform runner manifests/entitlements, CI build definitions ([ci-build.yml](file:///d:/AmrAyman/projectx/.github/workflows/ci-build.yml)), and honest cross-platform assessments.

---

## 2. Desktop Packaging (Windows, Linux, macOS)

### Standalone Backend + Flutter Launcher Design
- **Backend CLI Entrypoint ([app/cli.py](file:///d:/AmrAyman/projectx/backend/app/cli.py)):** Exposes `--host`, `--port`, `--download-dir`, `--database-path`, `--ffmpeg-path`, and `--ffprobe-path` so desktop bundles can point backend storage cleanly to user-writable OS directories without hardcoded `.venv` paths.
- **PyInstaller Spec ([socialdx_backend.spec](file:///d:/AmrAyman/projectx/backend/packaging/socialdx_backend.spec)):** Collects `yt_dlp`, `gallery_dl`, `sqlalchemy`, `uvicorn`, `pydantic`, and `pydantic_settings` submodules cleanly into a standalone `social-dx-backend` binary when PyInstaller is available.
- **Native Desktop Runner Updates:**
  - **Windows:** Window title updated to `Social DX` in [main.cpp](file:///d:/AmrAyman/projectx/frontend/windows/runner/main.cpp) and version info updated in [Runner.rc](file:///d:/AmrAyman/projectx/frontend/windows/runner/Runner.rc). Packaging script: [package_windows.ps1](file:///d:/AmrAyman/projectx/scripts/package_windows.ps1).
  - **Linux:** GTK window title updated to `Social DX` in [my_application.cc](file:///d:/AmrAyman/projectx/frontend/linux/runner/my_application.cc). Packaging script: [package_linux.sh](file:///d:/AmrAyman/projectx/scripts/package_linux.sh) (verifies `gtk+-3.0`, `clang`, `cmake`, `ninja-build`).
  - **macOS:** Added `com.apple.security.network.client` (`<true/>`) to both [Release.entitlements](file:///d:/AmrAyman/projectx/frontend/macos/Runner/Release.entitlements) and [DebugProfile.entitlements](file:///d:/AmrAyman/projectx/frontend/macos/Runner/DebugProfile.entitlements) so sandboxed macOS release builds can reach local and remote FastAPI instances. Packaging script: [package_macos.sh](file:///d:/AmrAyman/projectx/scripts/package_macos.sh).

### Build Verification Status on This Host
- **Local Windows host:** Visual Studio "Desktop development with C++", Windows Developer Mode, Android SDK, Linux GTK toolchain, and macOS Xcode are **not installed** on this machine; therefore `package_windows.ps1` validates prerequisites and fails fast with exact instructions, and native Windows/Linux/macOS/Android binaries were not compiled locally.
- **CI Matrix ([ci-build.yml](file:///d:/AmrAyman/projectx/.github/workflows/ci-build.yml)):** Defines GitHub-hosted builds for `windows-latest`, `ubuntu-latest`, `macos-latest`, Android APK, and Web.

---

## 3. Android & iOS Feasibility Assessment

### What Was Implemented in Native Configs
- **Android:**
  - Added `<uses-permission android:name="android.permission.INTERNET" />` and `android:label="Social DX"` to [AndroidManifest.xml](file:///d:/AmrAyman/projectx/frontend/android/app/src/main/AndroidManifest.xml).
  - Added [network_security_config.xml](file:///d:/AmrAyman/projectx/frontend/android/app/src/main/res/xml/network_security_config.xml) requiring HTTPS by default while permitting cleartext loopback HTTP strictly for `10.0.2.2`, `127.0.0.1`, and `localhost`.
  - [PlatformInfo.defaultBackendUrl](file:///d:/AmrAyman/projectx/frontend/lib/core/utils/platform_info_io.dart) defaults Android emulators cleanly to `http://10.0.2.2:8000`.
- **iOS:**
  - Updated `CFBundleDisplayName` and `CFBundleName` to `Social DX` and configured `NSAppTransportSecurity` (`NSAllowsLocalNetworking = true`) in [Info.plist](file:///d:/AmrAyman/projectx/frontend/ios/Runner/Info.plist) so iOS devices can connect to local-network backends without opening arbitrary insecure HTTP.

### Engineering & Store Feasibility Conclusions
1. **Companion-Backend Architecture (Recommended & Implemented):**
   - Running Python `3.12+`, `yt-dlp` updates, `gallery-dl`, and full `ffmpeg`/`ffprobe` binaries inside mobile sandboxes creates heavy APK/IPA bloat (~60–150+ MB), rapid extractor staleness when platforms change without App Store re-review, and severe iOS background execution / JIT restrictions (`NSAllowsLocalNetworking` + remote or LAN FastAPI backend cleanly avoids all three).
2. **Android Background & Storage Considerations:**
   - Android 13+ scoped storage and background process limits favor keeping extraction/transcoding on the FastAPI server and streaming completed files over HTTP (`GET /downloads/{id}/file`) or triggering downloads via OS download APIs when Android native storage saving is added.
3. **iOS App Store Guidelines (Section 5.2):**
   - Self-contained social media downloader apps often face App Store review scrutiny around third-party platform terms; clearly separating a clean companion client connected to a user-owned backend preserves technical feasibility cleanly.

---

## 4. Web Compatibility Assessment & Implementation

### Implemented Web Support
- **Browser Attachment Delivery (`GET /api/v1/downloads/{download_id}/file`):**
  - Strictly scoped by server-assigned `download_id` (no raw filesystem paths accepted), re-checks `is_relative_to(resolved_download_dir)`, supports single files as well as individual gallery items via `?item_index=`, and sets `Content-Disposition: attachment`.
  - CORS middleware exposes `Content-Disposition` alongside `GET`, `POST`, `PUT`, `DELETE`, `OPTIONS`.
- **Wasm-Safe Browser Download Client:** [web_downloader_web.dart](file:///d:/AmrAyman/projectx/frontend/lib/core/utils/web_downloader_web.dart) uses `package:web/web.dart` (`HTMLAnchorElement`) conditionally imported via `dart.library.js_interop`, adding a **"Save File" / "حفظ الملف"** action directly on completed tasks in Web browsers.
- **PWA / Web Metadata:** Updated [index.html](file:///d:/AmrAyman/projectx/frontend/web/index.html) and [manifest.json](file:///d:/AmrAyman/projectx/frontend/web/manifest.json) with **Social DX** branding, viewport metadata, and dark palette (`#101114` / `#5865F2`).
- **Build Result:** `scripts/package_web.ps1` / `flutter build web --release --no-pub` builds cleanly (including Wasm dry-run).

### Web Compatibility Limitations
1. **No Direct Host Filesystem Access:** Browsers isolate the web app from OS folders (`Open File` / `Open Folder` and local path preferences are intentionally omitted on Web via `PlatformInfo.supportsLocalFileOpening`).
2. **Mixed-Content Browser Policy:** If the Flutter Web UI is served over HTTPS from a remote host, modern browsers block `http://` backend calls unless the backend also terminates HTTPS (or runs on `http://127.0.0.1` / `http://localhost` locally).
3. **CORS Origin Allowlist:** Deployment on a custom domain requires setting `SOCIAL_DX_CORS_ORIGIN_REGEX` on the backend.
4. **Multi-item Gallery Browser Downloads:** Galleries store multiple server items; Web users download slides individually from Task Details (`?item_index=...`) unless a ZIP bundler is added later.
