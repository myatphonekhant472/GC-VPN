# GC VPN fork patch plan

Base: `hiddify/hiddify-app` commit `397221b5ced7571f168b0337a879d485fcc1009b`
(2026-12-19), version 6.1.0+60100, GPL-3.0, Flutter ^3.50.3 / Dart ^3.10.4.
Verified by plain-text inspection of the clone in `../upstream-hiddify/`
(no upstream code was executed).

**Implemented 2026-12-20:** `../scripts/apply_gc_vpn_patch.py` performs
sections 1–2 deterministically (label, applicationId, version, icons,
activation source, intro-route gate, NOTICE) and
`../.github/workflows/build-gc-vpn-apk.yml` builds the APK in CI.
Remaining manual items: in-app title strings, plan/expiry display on home,
backend HTTPS deployment, signing secrets, first CI run + phone test.

## 1. Rebrand (Android)

| File | Change |
|---|---|
| `android/app/src/main/AndroidManifest.xml` | `android:label="Hiddify"` (3 places) → `android:label="GC VPN"` |
| `android/app/build.gradle` | `applicationId "app.hiddify.com"` → `applicationId "me.gcworld.gcvpn"` (own id so it installs beside Hiddify and updates are ours) |
| `android/app/src/main/res/mipmap-*/` + adaptive icon | Replace launcher icons with `assets/gc-vpn-icon-512.png` (blue/purple GC shield, no bottom text, supplied 2026-12-20) |
| `pubspec.yaml` | `version: 0.1.0+1` for GC VPN's own release line |
| In-app strings (`assets/translations/en.i18n.json`, app title) | "Hiddify" → "GC VPN" in user-visible titles only; keep attribution/license screens intact (GPL) |

## 2. Activation feature

Activation-code-only since 2026-12-20 (Myat's decision, reversing the
earlier hybrid entry): the entry screen accepts no direct subscription
link or VLESS/Outline key paste, and every in-app add-profile surface
(deep link, home widget, shortcut paste, opened files) is disabled.
Subscription sync/update of the imported profile stays for renewals.

Copy in:
- `activation_client.dart` → `lib/features/activation/activation_client.dart`
- `activation_page.dart` → `lib/features/activation/activation_page.dart`

Wire-up:
1. On first launch (no profile yet), route to `ActivationPage` instead of
   the empty home screen.
2. Generate `deviceId` once via `ActivationClient.newDeviceId()`, persist
   in SharedPreferences.
3. `baseUrl` = production activation API, e.g. `https://activate.gcworld.me`
   (compile-time `--dart-define=GC_ACTIVATE_URL=...` so test builds can
   point at a local backend).
4. On success, import the fetched config with the existing importer —
   `ref.read(addProfileNotifierProvider.notifier).addClipboard(result.config)`
   (`lib/features/profile/notifier/profile_notifier.dart:138`; it already
   parses `vless://` and `ss://` links, so both VLESS+Reality and Outline
   customers work with no core changes).
5. Show plan + expiry from the activation response on the home screen;
   re-check `/v1/activate` on app start so expiry/revoke take effect.

## 3. Signing & release

- Generate a GC VPN release keystore; **Myat keeps the keystore + passwords
  in Vaultwarden** (losing it means customers must reinstall).
- Build in GitHub Actions on the fork: `make android-prepare` →
  `make android-release`, upload APK as a release asset.
- Publish fork source (GPL-3.0 obligation) with `LICENSE.md` and notices
  preserved; add a NOTICE crediting Hiddify.

## 4. Backend production checklist

- Run `backend/gc_activation.py serve` behind HTTPS (Caddy/Cloudflare
  Tunnel) at e.g. `activate.gcworld.me`; never expose plain HTTP.
- `GC_CODE_PEPPER` from a secret store, never in git.
- DB on an encrypted volume, mode 0600, backed up (it holds customer
  configs). Consider fetching configs from the panel instead of storing
  them, as a later hardening step.
- Admin flow per customer: create key in panel → save key to a temp file →
  `gc_activation.py create --customer NAME --protocol vless|outline
  --config-file key.txt --days 30 --devices 1 --plan Basic` → send the
  printed code to the customer → delete the temp file.
- Renewal: `extend --customer NAME --days 30`. Cut-off: `revoke`.

## Language (2026-12-20)

English + Myanmar only. GC surfaces use `gc_strings.dart`; the choice
persists in the upstream `locale` preference (default: Myanmar phone →
Myanmar, otherwise English), so upstream advanced pages follow it via
the upstream partial `my` locale (untranslated keys fall back to English).
