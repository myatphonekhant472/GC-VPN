#!/usr/bin/env python3
"""Transform a pristine hiddify/hiddify-app checkout into GC VPN.

Usage:
    python3 scripts/apply_gc_vpn_patch.py <fork-dir> [--version 0.1.0+1]

Run from the gc-vpn-app repo root (the folder containing app-patch/ and
assets/). Deterministic and idempotent: safe to re-run. Fails loudly if an
expected upstream anchor is missing, so an upstream change cannot silently
produce a half-branded build. No upstream code is executed by this script.
"""
import argparse
import base64
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # gc-vpn-app/
APP_NAME = "GC VPN"
APPLICATION_ID = "me.gcworld.gcvpn"


def fail(msg: str) -> None:
    sys.exit(f"apply_gc_vpn_patch: ERROR: {msg}")


def replace(path: Path, old: str, new: str, *, required: bool = True, count: int = 0) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text and old not in text:
        return  # already applied
    if old not in text:
        if required:
            fail(f"anchor not found in {path}: {old!r}")
        return
    path.write_text(text.replace(old, new, count) if count else text.replace(old, new),
                    encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("fork", help="path to the hiddify-app checkout to transform")
    ap.add_argument("--version", default="0.1.0+1", help="GC VPN version (default 0.1.0+1)")
    args = ap.parse_args()
    fork = Path(args.fork).resolve()
    if not (fork / "pubspec.yaml").is_file():
        fail(f"{fork} does not look like a hiddify-app checkout (no pubspec.yaml)")

    # 1. Android label: Hiddify -> GC VPN (application + activities + receiver)
    manifest = fork / "android/app/src/main/AndroidManifest.xml"
    replace(manifest, 'android:label="Hiddify"', f'android:label="{APP_NAME}"')

    # 2. applicationId (namespace stays com.hiddify.hiddify so Kotlin packages
    #    and the core bindings keep working; only the install identity changes)
    gradle = fork / "android/app/build.gradle"
    replace(gradle, 'applicationId "app.hiddify.com"', f'applicationId "{APPLICATION_ID}"')

    # 3. Version + description in pubspec.yaml (name stays `hiddify`: every
    #    Dart import is package:hiddify/... and renaming breaks the build)
    pubspec = fork / "pubspec.yaml"
    text = pubspec.read_text(encoding="utf-8")
    text, n = re.subn(r"^version: .*$", f"version: {args.version}", text, count=1, flags=re.M)
    if n != 1:
        fail("version line not found in pubspec.yaml")
    text = text.replace(
        "description: Cross Platform Multi Protocol Proxy Frontend.",
        "description: GC VPN by GC IT Solutions (based on Hiddify, GPL-3.0).",
    )
    pubspec.write_text(text, encoding="utf-8")

    # 4. Launcher icons from assets/ (shield/GC only, no bottom text).
    #    One 512px PNG per density folder; Android scales it. The upstream
    #    .webp icons must go, or the resource name is duplicated.
    icon = ROOT / "assets/gc-vpn-icon-512.png"
    if not icon.is_file():
        # The GitHub snapshot push is text-only, so the icon also ships as
        # base64 text and is decoded here in CI.
        encoded = ROOT / "assets/gc-vpn-icon-512.png.b64"
        if not encoded.is_file():
            fail(f"missing {icon} and {encoded}")
        icon.write_bytes(base64.b64decode(encoded.read_text(encoding="utf-8")))
    res = fork / "android/app/src/main/res"
    for density in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
        folder = res / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("ic_launcher", "ic_launcher_round"):
            (folder / f"{name}.webp").unlink(missing_ok=True)
            shutil.copyfile(icon, folder / f"{name}.png")
    # Adaptive icon: GC foreground on the logo's dark background.
    fg_dir = res / "drawable-nodpi"
    fg_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(icon, fg_dir / "ic_launcher_foreground.png")
    # mipmap-anydpi-v26/ic_launcher*.xml already point at
    # @drawable/ic_launcher_foreground, which now resolves to the GC PNG.
    bg = res / "values/ic_launcher_background.xml"
    if bg.is_file():
        text = bg.read_text(encoding="utf-8")
        text = re.sub(r"#[0-9A-Fa-f]{6,8}", "#0B1220", text, count=1)
        bg.write_text(text, encoding="utf-8")

    # 4b. Splash screens: replace every Hiddify splash surface, not just the
    # launcher icon. Android 12+ uses android12splash.xml; older Android and
    # the pre-Flutter window use splash.png through splash_window.xml.
    splash_dir = res / "drawable-xxxhdpi"
    splash_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(icon, splash_dir / "splash.png")
    (res / "drawable/android12splash.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<bitmap xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    android:gravity="center"\n'
        '    android:src="@drawable/splash" />\n',
        encoding="utf-8",
    )
    for colors in (res / "values/colors.xml", res / "values-night/colors.xml"):
        if colors.is_file():
            text = colors.read_text(encoding="utf-8")
            text = re.sub(
                r'(<color name="splash_background">)#[0-9A-Fa-f]{6,8}(</color>)',
                r"\g<1>#0B1220\g<2>",
                text,
            )
            colors.write_text(text, encoding="utf-8")

    # In-app logo (native splash precache, home title, about/intro pages).
    gc_logo = ROOT / "assets/gc-logo.svg"
    if not gc_logo.is_file():
        fail(f"missing {gc_logo}")
    shutil.copyfile(gc_logo, fork / "assets/images/logo.svg")

    # 4c. App identity and update source. Without this, Constants.appName is
    # still Hiddify and the updater checks/downloads Hiddify releases, which
    # would replace GC VPN with the upstream app.
    constants = fork / "lib/core/model/constants.dart"
    for old, new in (
        ('static const appName = "Hiddify";',
         f'static const appName = "{APP_NAME}";'),
        ('static const githubUrl = "https://github.com/hiddify/hiddify-next";',
         'static const githubUrl = "https://github.com/myatphonekhant472/GC-VPN";'),
        ('static const githubReleasesApiUrl = "https://api.github.com/repos/hiddify/hiddify-app/releases";',
         'static const githubReleasesApiUrl = "https://api.github.com/repos/myatphonekhant472/GC-VPN/releases";'),
        ('static const githubLatestReleaseUrl = "https://github.com/hiddify/hiddify-app/releases/latest";',
         'static const githubLatestReleaseUrl = "https://github.com/myatphonekhant472/GC-VPN/releases/latest";'),
        ('static const telegramChannelUrl = "https://t.me/hiddify";',
         'static const telegramChannelUrl = "https://t.me/Arcade2028";'),
        ('static const telegramChannelHandle = "@hiddify";',
         'static const telegramChannelHandle = "@Arcade2028";'),
        ('static const telegramChannelAppUrl = "tg://resolve?domain=hiddify";',
         'static const telegramChannelAppUrl = "tg://resolve?domain=Arcade2028";'),
        ('static const bugReportGithubIssueUrl = "https://github.com/hiddify/hiddify-app/issues/new";',
         'static const bugReportGithubIssueUrl = "https://github.com/myatphonekhant472/GC-VPN/issues/new";'),
    ):
        replace(constants, old, new)

    # 4d. In-app title and connect-button logo. The home title comes from the
    # translation files (not Constants.appName), and the connect button draws
    # the Hi mark from hard-coded paths in its painter, so replacing
    # logo.svg alone leaves both showing Hiddify.
    for translation in (fork / "assets/translations").glob("*.i18n.json"):
        text = translation.read_text(encoding="utf-8")
        updated = re.sub(r'"appTitle": "[^"]*"', f'"appTitle": "{APP_NAME}"', text)
        if updated != text:
            translation.write_text(updated, encoding="utf-8")

    painter = fork / "lib/features/home/widget/eclipse_button_painter.dart"
    text = painter.read_text(encoding="utf-8")
    gc_paint_logo = '''void _paintLogo(Canvas c, Rect r, {required Color color, List<_Part>? parts, Color? ghost}) {
  c.save();
  c.translate(r.left, r.top);
  c.scale(r.width / 64);
  final fill = parts == null
      ? 1.0
      : parts.map((part) => part.fill * part.opacity).reduce((a, b) => a + b) / parts.length;
  if (fill < 1) c.clipRect(Rect.fromLTRB(-2, 62 - fill * 58, 66, 66));
  final shield = Path()
    ..moveTo(32, 4)
    ..lineTo(54, 12)
    ..lineTo(54, 30)
    ..cubicTo(54, 45, 45, 55, 32, 61)
    ..cubicTo(19, 55, 10, 45, 10, 30)
    ..lineTo(10, 12)
    ..close();
  if (ghost != null) c.drawPath(shield, Paint()..color = ghost);
  c.drawPath(
    shield,
    Paint()
      ..shader = ui.Gradient.linear(
        const Offset(10, 4),
        const Offset(54, 61),
        [const Color(0xFF2E7CF6).withValues(alpha: color.a), const Color(0xFF8B3DFF).withValues(alpha: color.a)],
      ),
  );
  final inner = Path()
    ..moveTo(32, 9)
    ..lineTo(49, 15.5)
    ..lineTo(49, 30)
    ..cubicTo(49, 42, 42, 50, 32, 55.5)
    ..cubicTo(22, 50, 15, 42, 15, 30)
    ..lineTo(15, 15.5)
    ..close();
  c.drawPath(inner, Paint()..color = const Color(0xFF0B1220).withValues(alpha: .28 * color.a));
  final text = TextPainter(
    text: TextSpan(
      text: 'GC',
      style: TextStyle(color: Colors.white.withValues(alpha: color.a), fontSize: 17, fontWeight: FontWeight.w700),
    ),
    textDirection: TextDirection.ltr,
  )..layout();
  text.paint(c, Offset(32 - text.width / 2, 32 - text.height / 2));
  c.restore();
}
'''
    updated, n = re.subn(
        r"void _paintLogo\(Canvas c, Rect r, \{required Color color, List<_Part>\? parts, Color\? ghost\}\) \{.*?\n\}\n",
        gc_paint_logo,
        text,
        count=1,
        flags=re.S,
    )
    if n != 1 and "text: 'GC'" not in text:
        fail("connect-button logo painter anchor not found")
    if n == 1:
        painter.write_text(updated, encoding="utf-8")

    # 4e. Exact GC logo artwork in-app. The painter above is only a fallback;
    # header/about/intro and the connect button use the supplied PNG itself.
    shutil.copyfile(icon, fork / "assets/images/gc-logo.png")
    pubspec = fork / "pubspec.yaml"
    text = pubspec.read_text(encoding="utf-8")
    if "assets/images/gc-logo.png" not in text:
        text = text.replace(
            "    - assets/images/logo.svg\n",
            "    - assets/images/logo.svg\n    - assets/images/gc-logo.png\n",
            1,
        )
        pubspec.write_text(text, encoding="utf-8")
    for rel, old, new in (
        (
            "lib/features/home/widget/home_page.dart",
            "Assets.images.logo.svg(width: 24, height: 24)",
            "ClipRRect(borderRadius: BorderRadius.circular(6), child: Image.asset('assets/images/gc-logo.png', width: 24, height: 24))",
        ),
        (
            "lib/features/about/widget/about_page.dart",
            "Assets.images.logo.svg(width: 64, height: 64)",
            "ClipRRect(borderRadius: BorderRadius.circular(14), child: Image.asset('assets/images/gc-logo.png', width: 64, height: 64))",
        ),
        (
            "lib/features/intro/widget/intro_page.dart",
            "return Assets.images.logo.svg(width: size, height: size);",
            "return ClipRRect(borderRadius: BorderRadius.circular(size * .22), child: Image.asset('assets/images/gc-logo.png', width: size, height: size));",
        ),
        (
            "lib/features/home/widget/connection_button.dart",
            "drawLogo: !useImage,",
            "drawLogo: false,",
        ),
        (
            "lib/features/home/widget/connection_button.dart",
            "child: useImage ? Padding(padding: const EdgeInsets.all(36), child: image.image()) : null,",
            "child: useImage ? Padding(padding: const EdgeInsets.all(36), child: image.image()) : Padding(padding: const EdgeInsets.all(14), child: ClipOval(child: Image.asset('assets/images/gc-logo.png', fit: BoxFit.cover))),",
        ),
    ):
        path = fork / rel
        text = path.read_text(encoding="utf-8")
        if old in text:
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
        elif new not in text:
            fail(f"logo anchor not found in {rel}")

    # 4f. Customer lockdown: after first-launch activation/key entry, customers
    # cannot add another profile, share/copy/view the key or config, edit the
    # profile, or see which protocol/setup a server uses. Subscription update
    # (sync) stays, so renewals still reach the app.
    def lockdown(rel, pairs):
        path = fork / rel
        text = path.read_text(encoding="utf-8")
        for old, new in pairs:
            if old in text:
                text = text.replace(old, new, 1)
            elif new not in text:
                fail(f"lockdown anchor not found in {rel}: {old[:60]}")
        path.write_text(text, encoding="utf-8")

    # Home: no add-profile (+) button.
    home = fork / "lib/features/home/widget/home_page.dart"
    text = home.read_text(encoding="utf-8")
    text, n = re.subn(
        r"          Semantics\(\n            key: const ValueKey\(\"profile_add_button\"\).*?\n          \),\n",
        "",
        text,
        count=1,
        flags=re.S,
    )
    if n != 1 and "profile_add_button" in text:
        fail("home add-profile button anchor not found")
    home.write_text(text, encoding="utf-8")

    lockdown(
        "lib/features/profile/widget/profile_tile.dart",
        [
            (
                "final showActionButton = profile is RemoteProfileEntity || !isMain;",
                "final showActionButton = profile is RemoteProfileEntity;",
            ),
            (
                """      if (isMain) {
        if (Breakpoint(context).isMobile()) {
          ref.read(bottomSheetsNotifierProvider.notifier).showProfilesOverview();
        } else {
          context.goNamed('profiles');
        }
        return;
      }""",
                """      if (isMain) {
        return;
      }""",
            ),
            (
                "child: ProfileActionButton(profile, !isMain, squareBottom: showLinks),",
                "child: ProfileActionButton(profile, false, squareBottom: showLinks),",
            ),
            (
                """    final Widget? trailing = isMain
        ? const Icon(Icons.arrow_drop_down_rounded)
        : profile.pinned""",
                """    final Widget? trailing = isMain
        ? null
        : profile.pinned""",
            ),
        ],
    )

    # Settings: no import/export menu (config export leaks the setup), no
    # subscription/chain sections (add-profile and profile-choice surfaces).
    settings = fork / "lib/features/settings/overview/settings_page.dart"
    text = settings.read_text(encoding="utf-8")
    text, n = re.subn(
        r"        actions: \[\n          MenuAnchor\(.*?\n          const Gap\(8\),\n        \],",
        "        actions: const [Gap(8)],",
        text,
        count=1,
        flags=re.S,
    )
    if n != 1 and "exportJsonClipboard" in text.split("body:")[0]:
        fail("settings import/export menu anchor not found")
    text, n = re.subn(
        r"          SettingsSection\(\n            title: t\.pages\.settings\.subscription\.title,.*?\n          \),\n          const ChainSection\(\),\n",
        "",
        text,
        count=1,
        flags=re.S,
    )
    if n != 1 and "const ChainSection()," in text:
        fail("settings subscription/chain anchor not found")
    # GC: button back to activation/link entry to replace the key.
    if "Key အသစ် ထည့်မယ်" not in text:
        text, n = re.subn(
            r"(      body: ListView\(\n        children: \[\n)",
            r"\1          SettingsSection(\n"
            r"            title: 'Key အသစ် ထည့်မယ်',\n"
            r"            icon: Icons.key_rounded,\n"
            r"            subtitle: const Text('Activation code / Subscription link အသစ် ထည့်ရန်'),\n"
            r"            onTap: () => context.go('/intro?replace=1'),\n"
            r"          ),\n",
            text, count=1)
        if n != 1:
            fail("settings replace-key anchor not found")
    settings.write_text(text, encoding="utf-8")

    # About: keep Source code (GC repo) + Telegram (@Arcade2028) only;
    # remove Report a problem / Terms / Privacy (Hiddify website links).
    about = fork / "lib/features/about/widget/about_page.dart"
    text = about.read_text(encoding="utf-8")
    for key in ("reportProblem", "termsAndConditions", "privacyPolicy"):
        text, n = re.subn(
            r"              ListTile\(\n                title: Text\(t\.pages\.about\." + key + r"\),.*?\n              \),\n",
            "", text, count=1, flags=re.S)
        if n != 1 and f"t.pages.about.{key}" in text:
            fail(f"about {key} tile anchor not found")
    text, n = re.subn(
        r"      if \(appInfo\.release\.allowCustomUpdateChecker\)\n        SwitchListTile\.adaptive\(\n          title: Text\(t\.pages\.about\.betaUpdates\),.*?\n        \),\n",
        "", text, count=1, flags=re.S)
    if n != 1 and "betaUpdates" in text:
        fail("about betaUpdates tile anchor not found")
    about.write_text(text, encoding="utf-8")

    # Proxy list/card: hide protocol/setup type, disable proxy-info (config) view.
    for rel in (
        "lib/features/proxy/widget/proxy_tile.dart",
        "lib/features/proxy/active/active_proxy_card.dart",
    ):
        path = fork / rel
        text = path.read_text(encoding="utf-8")
        text = re.sub(
            r"ProxyTypeLabel\(\s*proxy\.typeWithoutStatus,.*?style: faded \? TextStyle\(color: theme\.colorScheme\.onSurfaceVariant\.withValues\(alpha: _fadedAlpha\)\) : null,\s*\)",
            "const SizedBox.shrink()",
            text,
            flags=re.S,
        )
        text = re.sub(
            r"ProxyTypeLabel\(\s*hop\?\.type \?\? card\.hopMode\.present\(t\),\s*style: theme\.textTheme\.labelMedium\?\.copyWith\(color: s\.onSurfaceVariant\),\s*\)",
            "const SizedBox.shrink()",
            text,
            flags=re.S,
        )
        text = re.sub(
            r"ProxyTypeLabel\([^)]*\)",
            "const SizedBox.shrink()",
            text,
        )
        text = text.replace(
            "onLongPress: () async => await ref.read(dialogNotifierProvider.notifier).showProxyInfo(outboundInfo: proxy),",
            "onLongPress: null,",
        )
        text = text.replace(
            "await ref.read(dialogNotifierProvider.notifier).showProxyInfo(outboundInfo: server);",
            "",
        )
        text = text.replace(
            ": () => ref.read(dialogNotifierProvider.notifier).showProxyInfo(outboundInfo: hop),",
            ": () {},",
        )
        text = text.replace("onLongPress: () => context.goNamed('chainOptions'),", "onLongPress: null,")
        if "showProxyInfo" in text:
            fail(f"proxy-info surface remains in {rel}")
        path.write_text(text, encoding="utf-8")

    # Deep links must not add profiles after activation either.
    routing = fork / "lib/core/router/go_router/routing_config_notifier.dart"
    text = routing.read_text(encoding="utf-8")
    text = re.sub(
        r"            WidgetsBinding\.instance\.addPostFrameCallback\(\n              \(_\) =>\n                  ref\.read\(bottomSheetsNotifierProvider\.notifier\)\.showAddProfile\(url: url, triggeredByDeepLink: true\),\n            \);\n",
        "",
        text,
    )
    text = re.sub(
        r"          WidgetsBinding\.instance\.addPostFrameCallback\(\n            \(_\) => ref\.read\(bottomSheetsNotifierProvider\.notifier\)\.showAddProfile\(url: url, triggeredByDeepLink: true\),\n          \);\n",
        "",
        text,
    )
    if "showAddProfile(url: url" in text:
        fail("deep-link add-profile surface remains")
    # No profile (e.g. key deleted) -> back to the activation/link entry screen,
    # never an empty home where outside keys could be added.
    text = text.replace(
        """    final bool showProfilesAction;
    if (isMobileBreakpoint == true) {
      showProfilesAction = false;
    } else {
      showProfilesAction = ref.watch(hasAnyProfileProvider).value ?? false;
    }""",
        """    final hasAnyProfile = ref.watch(hasAnyProfileProvider).value;
    final bool showProfilesAction;
    if (isMobileBreakpoint == true) {
      showProfilesAction = false;
    } else {
      showProfilesAction = hasAnyProfile ?? false;
    }""",
        1,
    )
    text = text.replace(
        """        } else if (state.matchedLocation == '/intro') {
          // Intro is completed
          // Current page in '/intro'""",
        """        } else if (state.matchedLocation == '/intro') {
          if (hasAnyProfile == false) return null;
          // Intro is completed
          // Current page in '/intro'""",
        1,
    )
    if "hasAnyProfile == false) {\n          return '/intro';" not in text:
        text = text.replace(
            """        } else if (url != null && isHomeWidgetLink(Uri.parse(url))) {""",
            """        } else if (hasAnyProfile == false) {
          return '/intro';
        } else if (url != null && isHomeWidgetLink(Uri.parse(url))) {""",
            1,
        )
    if "hasAnyProfile == false) {\n          return '/intro';" not in text:
        fail("no-profile redirect anchor not found")
    # Expired / out-of-traffic / long-broken subscription also returns to the
    # activation screen so a fresh link or code can be entered.
    if "gcNeedsActivation" not in text:
        text = text.replace(
            "import 'package:hiddify/features/profile/notifier/active_profile_notifier.dart';",
            "import 'package:hiddify/core/preferences/preferences_provider.dart';\n"
            "import 'package:hiddify/features/profile/model/profile_entity.dart';\n"
            "import 'package:hiddify/features/profile/notifier/active_profile_notifier.dart';\n"
            "import 'package:hiddify/features/profile/notifier/profiles_update_notifier.dart';",
            1,
        )
        text = text.replace(
            "    final hasAnyProfile = ref.watch(hasAnyProfileProvider).value;",
            """    final hasAnyProfile = ref.watch(hasAnyProfileProvider).value;
    final gcActive = ref.watch(activeProfileProvider).value;
    var gcProfileInvalid = false;
    if (gcActive is RemoteProfileEntity) {
      final info = gcActive.subInfo;
      if (info != null &&
          ((info.isExpired && !info.hasNoExpiry) || (info.total > 0 && info.consumption >= info.total))) {
        gcProfileInvalid = true;
      }
      final prefs = ref.watch(sharedPreferencesProvider).value;
      if (prefs != null) {
        final since = ForegroundProfilesUpdateNotifier.readFailingSince(prefs)[gcActive.id];
        if (since != null &&
            DateTime.now().difference(since) >= const Duration(days: 1) &&
            !gcActive.lastUpdate.isAfter(since)) {
          gcProfileInvalid = true;
        }
      }
    }
    final gcNeedsActivation = hasAnyProfile == false || gcProfileInvalid;""",
            1,
        )
        text = text.replace("if (hasAnyProfile == false) return null;", "if (gcNeedsActivation || state.uri.queryParameters['replace'] == '1') return null;", 1)
        text = text.replace(
            "} else if (hasAnyProfile == false) {\n          return '/intro';",
            "} else if (gcNeedsActivation) {\n          return '/intro';",
            1,
        )
        if "gcNeedsActivation" not in text:
            fail("expired-profile redirect anchor not found")
    routing.write_text(text, encoding="utf-8")
    routing.write_text(text, encoding="utf-8")

    # 5. Activation feature source
    dest = fork / "lib/features/activation"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("activation_client.dart", "activation_page.dart", "activation_gate.dart"):
        src = ROOT / "app-patch" / name
        if not src.is_file():
            fail(f"missing {src}")
        shutil.copyfile(src, dest / name)

    # 6. Wire the gate into routing: first launch (intro not completed)
    #    shows activation instead of the upstream intro page.
    router = fork / "lib/core/router/go_router/routing_config_notifier.dart"
    replace(
        router,
        "import 'package:hiddify/features/intro/widget/intro_page.dart';",
        "import 'package:hiddify/features/activation/activation_gate.dart';\n"
        "import 'package:hiddify/features/intro/widget/intro_page.dart';",
    )
    replace(
        router,
        "GoRoute(name: 'intro', path: '/intro', builder: (_, _) => const IntroPage()),",
        "GoRoute(name: 'intro', path: '/intro', builder: (_, _) => const ActivationGate()),\n"
        "        GoRoute(name: 'activate', path: '/activate', builder: (_, _) => const ActivationGate()),",
    )

    # 7. GPL attribution: keep upstream LICENSE.md untouched, add a NOTICE.
    notice = fork / "NOTICE-GC-VPN.md"
    notice.write_text(
        "# GC VPN\n\n"
        "GC VPN is a modified version of Hiddify "
        "(https://github.com/hiddify/hiddify-app), licensed under GPL-3.0; "
        "see LICENSE.md. Modifications by GC IT Solutions: GC VPN branding, "
        "applicationId me.gcworld.gcvpn, and an activation-code first-launch "
        "screen. Not endorsed by the Hiddify project. Corresponding source: "
        "the gc-vpn-app repository (patch + pinned upstream commit).\n",
        encoding="utf-8",
    )

    print(f"GC VPN patch applied to {fork} (version {args.version})")


if __name__ == "__main__":
    main()
