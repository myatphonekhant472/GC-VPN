# GC Bridge

Formerly GC VPN; renamed in v1.0.5 (2026-12-21). Internal IDs (applicationId, repo name, activation backend) are unchanged so updates install over the old app.

Myat's VPN app for GC IT Solutions customers (Android, Windows, and Linux
`.deb` amd64 for Mint/Ubuntu/Debian since 2026-12-26; the Linux build is
`GC-Bridge-Linux-<version>-amd64.deb`, package/binary `gc-bridge`, app id
`me.gcworld.gcbridge`). Customers install one
GC Bridge APK and enter a short activation code (e.g. `GC-7K4P-9X2M`), which
fetches their Singapore VLESS+Reality or Outline (ss://) config from the
activation backend. Entry is activation-code-only since 2026-12-20: direct
subscription-link / key paste was removed so customers cannot bypass device
limits or use other services' keys in GC Bridge. English + Myanmar UI (Settings → Language; default follows the phone:
Myanmar phone → Myanmar, otherwise English) with Home / Settings
bottom navigation (approved design 2026-12-20; Usage tab removed
2026-12-21 as redundant — Home shows plan/GB/expiry/days-left/speed),
per-app proxy and auto-connect-on-launch in Settings; support/bug
reports go to Telegram @Arcade2028, never Hiddify.

## Status (2026-12-20)

| Part | State |
|---|---|
| Activation backend (`backend/`) | ✅ Working prototype, tests pass (dummy configs only) |
| Activation screen + client + gate (`app-patch/`) | ✅ Source written |
| Rebrand/activation patch script (`scripts/apply_gc_vpn_patch.py`) | ✅ Deterministic + idempotent, validated on a fixture |
| GitHub Actions APK workflow (`.github/workflows/`) | ✅ Ready, not yet run |
| Logo/icon (`assets/gc-vpn-icon-*.png`, shield/GC, no bottom text) | ✅ Wired by the patch script |
| Backend HTTPS deployment | ⛔ Pending (e.g. `activate.gcworld.me`) |
| APK build + phone test | ⛔ Pending first CI run |

Upstream: hiddify/hiddify-app @ `397221b5` (2026-12-19), v6.1.0+60100,
GPL-3.0, Flutter ^3.50.3, JDK 21 for release builds.

## Build the APK on GitHub Actions (Myat's steps)

This repo is the source of truth. CI checks out the pinned upstream commit
into `fork/`, applies the GC Bridge patch, and builds — no manual fork of
Hiddify and no Flutter/Android tooling on your laptop.

1. On GitHub (account `myatphonekhant472`), create a **public** repository
   named `gc-vpn-app` (public = GPL-3.0 source obligation satisfied).
   Do not initialize it with a README.
2. Push this folder to it:
   ```sh
   cd gc-vpn-app
   git init && git add -A && git commit -m "GC Bridge: activation backend, patch, CI"
   git branch -M main
   git remote add origin https://github.com/myatphonekhant472/gc-vpn-app.git
   git push -u origin main
   ```
   (`upstream-hiddify/` and `fork/` are gitignored; CI fetches upstream.)
3. On GitHub: **Actions → Build GC VPN APK → Run workflow** (workflow display name unchanged). Keep
   `activate_url` as `https://activate.gcworld.me` (or your backend URL)
   and version `0.1.0+1`.
4. When the run is green, open it and download the **gc-vpn-apk-0.1.0+1**
   artifact, unzip, and install `app-release.apk` on your phone.
5. Test privately: deploy the backend behind HTTPS, create a test code
   with your own test key (never send a real key in chat), enter the code
   in GC Bridge, and check VLESS and Outline both connect.

## Signing keystore (do this before giving the APK to customers)

Without secrets, CI debug-signs the APK — fine for your own test, but a
later properly-signed build will not install as an update over it.

1. Generate once (on GP63, needs JDK `keytool`):
   ```sh
   keytool -genkeypair -v -keystore gc-vpn-release.jks -alias gcvpn \
     -keyalg RSA -keysize 2048 -validity 10000
   ```
2. Store the `.jks` file **and both passwords in Vaultwarden**. Losing
   them means every customer must uninstall/reinstall.
3. Add GitHub repo secrets (Settings → Secrets and variables → Actions):
   `GC_KEYSTORE_BASE64` (`base64 -w0 gc-vpn-release.jks`),
   `GC_KEYSTORE_PASSWORD`, `GC_KEY_PASSWORD`, `GC_KEY_ALIAS` (= `gcvpn`).
4. Re-run the workflow; the log says "Release signing configured."

## Layout

- `backend/` — activation API + admin CLI (Python stdlib only)
- `app-patch/` — activation client/page/gate source + patch plan
- `assets/` — GC Bridge logo + launcher icons (shield/GC only, no text)
- `scripts/apply_gc_vpn_patch.py` — pristine Hiddify → GC Bridge transform
- `.github/workflows/build-gc-vpn-apk.yml` — CI APK build
- `upstream-hiddify/` — local pristine clone, reference only (gitignored)

## License

Hiddify is GPL-3.0. GC Bridge is a modified version, so distributing the APK
obliges us to offer the corresponding source under GPL-3.0 and keep all
copyright/license notices. See `LICENSE-NOTICE.md`. The backend in
`backend/` is separate original code and is not distributed to customers.
