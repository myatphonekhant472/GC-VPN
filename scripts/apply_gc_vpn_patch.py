#!/usr/bin/env python3
"""Transform a pristine hiddify/hiddify-app checkout into GC Bridge.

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
APP_NAME = "GC Bridge"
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
    ap.add_argument("--version", default="0.1.0+1", help="GC Bridge version (default 0.1.0+1)")
    args = ap.parse_args()
    # The +build part is Android's versionCode and must increase every
    # release; without it Flutter defaults versionCode to 1 and the APK
    # cannot install over the previous version (hit on 1.0.5, 2026-12-21).
    # Fail here, before the ~10-minute build, not after it.
    if not re.fullmatch(r"\d+\.\d+\.\d+\+\d+", args.version):
        fail(f"version must look like 1.0.5+6 (with +build number), got {args.version!r}")
    fork = Path(args.fork).resolve()
    if not (fork / "pubspec.yaml").is_file():
        fail(f"{fork} does not look like a hiddify-app checkout (no pubspec.yaml)")

    # 1. Android label: Hiddify -> GC Bridge (application + activities + receiver)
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
        "description: GC Bridge by GC IT Solutions (based on Hiddify, GPL-3.0).",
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

    # 4b2. Notification small icon + Quick Settings tile icon. Both use
    # @drawable/ic_stat_logo (ServiceNotification.setSmallIcon and the
    # TileService android:icon in the manifest), which upstream ships as
    # Hiddify "Hi" bars PNGs. Replace with a white GC G+power silhouette
    # vector: notification/tile icons are tinted by the system, so they
    # must be a monochrome alpha shape, not the colour logo. The density
    # PNGs must go or the resource name is duplicated.
    for density in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
        (res / f"drawable-{density}" / "ic_stat_logo.png").unlink(missing_ok=True)
        (res / f"drawable-{density}" / "ic_stat_logo.webp").unlink(missing_ok=True)
    (res / "drawable" / "ic_stat_logo.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    android:width="24dp"\n'
        '    android:height="24dp"\n'
        '    android:viewportWidth="512"\n'
        '    android:viewportHeight="512">\n'
        '    <path\n'
        '        android:pathData="M407,176 A176,176 0 1,0 407,336"\n'
        '        android:strokeColor="#FFFFFF"\n'
        '        android:strokeWidth="52"\n'
        '        android:strokeLineCap="round"\n'
        '        android:fillColor="#00000000" />\n'
        '    <path\n'
        '        android:pathData="M256,176 L256,268"\n'
        '        android:strokeColor="#FFFFFF"\n'
        '        android:strokeWidth="34"\n'
        '        android:strokeLineCap="round"\n'
        '        android:fillColor="#00000000" />\n'
        '    <path\n'
        '        android:pathData="M196,216 A84,84 0 1,0 316,216"\n'
        '        android:strokeColor="#FFFFFF"\n'
        '        android:strokeWidth="30"\n'
        '        android:strokeLineCap="round"\n'
        '        android:fillColor="#00000000" />\n'
        '</vector>\n',
        encoding="utf-8",
    )
    # Core event notifications use the colour launcher foreground as the
    # small icon; point them at the same silhouette for consistency.
    box_service = fork / "android/app/src/main/kotlin/com/hiddify/hiddify/bg/BoxService.kt"
    replace(box_service, "setSmallIcon(R.drawable.ic_launcher_foreground)",
            "setSmallIcon(R.drawable.ic_stat_logo)")

    # In-app logo (native splash precache, home title, about/intro pages).
    gc_logo = ROOT / "assets/gc-logo.svg"
    if not gc_logo.is_file():
        fail(f"missing {gc_logo}")
    shutil.copyfile(gc_logo, fork / "assets/images/logo.svg")

    # 4c. App identity and update source. Without this, Constants.appName is
    # still Hiddify and the updater checks/downloads Hiddify releases, which
    # would replace GC Bridge with the upstream app.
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
        # GC support/bug reports go to Myat's Telegram, never Hiddify
        # (2026-12-20). No GC privacy/terms pages exist yet, so those
        # constants point at the same Telegram instead of hiddify.com.
        # licenseUrl stays upstream: GPL attribution/source offer.
        ('static const bugReportEmail = "bug@hiddify.com";',
         'static const bugReportEmail = "";'),
        ('static const bugReportTelegramBot = "hiddify_issues_bot";',
         'static const bugReportTelegramBot = "Arcade2028";'),
        ('static const privacyPolicyUrl = "https://hiddify.com/privacy-policy/";',
         'static const privacyPolicyUrl = "https://t.me/Arcade2028";'),
        ('static const termsAndConditionsUrl = "https://hiddify.com/terms/";',
         'static const termsAndConditionsUrl = "https://t.me/Arcade2028";'),
    ):
        replace(constants, old, new)

    # 4d. In-app title and connect-button logo. The home title comes from the
    # translation files (not Constants.appName), and the connect button draws
    # the Hi mark from hard-coded paths in its painter, so replacing
    # logo.svg alone leaves both showing Hiddify.
    for translation in (fork / "assets/translations").glob("*.i18n.json"):
        text = translation.read_text(encoding="utf-8")
        updated = re.sub(r'"appTitle": "[^"]*"', f'"appTitle": "{APP_NAME}"', text)
        # Customer-visible upstream name in dialog/translation text (e.g. the
        # crash dialog "Hiddify crashed last time", seen 2026-12-22): rename
        # to GC Bridge in every language. Keep the GPL attribution line
        # ("info(rich)") and literal upstream CLI names (HiddifyCli) intact.
        lines = []
        for line in updated.split("\n"):
            if '"info(rich)"' not in line and '": "' in line:
                # values only: keys like "sendHiddify" are code identifiers
                key, _, value = line.partition('": "')
                value = value.replace("HiddifyCli", "\x00CLI\x00")
                value = value.replace("Hiddify", APP_NAME)
                value = value.replace("\x00CLI\x00", "HiddifyCli")
                line = key + '": "' + value
            lines.append(line)
        updated = "\n".join(lines)
        updated = updated.replace("https://hiddify.com/manager/",
                                  "https://t.me/Arcade2028")
        # Crash/problem report wording: reports go to GC IT Solutions on
        # Telegram (@Arcade2028, set in Constants above), not to a Hiddify
        # support bot / Sentry / email (those picker entries are removed
        # below). English + Myanmar; other languages keep the renamed text.
        for old, new in (
            ("Send a report so we can fix it. The logs come along.",
             "Send a report to GC IT Solutions on Telegram (@Arcade2028) "
             "so we can fix it. The logs come along."),
            ("ပြင်ဆင်နိုင်ရန် အစီရင်ခံစာ ပို့ပါ။ log များ တွဲပါသွားမည်။",
             "ပြင်ဆင်နိုင်ရန် Telegram (@Arcade2028) တွင် GC IT Solutions "
             "ထံ အစီရင်ခံစာ ပို့ပါ။ log များ တွဲပါသွားမည်။"),
            ("Tell us what went wrong. The logs come along.",
             "Tell GC IT Solutions on Telegram (@Arcade2028) what went "
             "wrong. The logs come along."),
            ("Could not send the report. Try email or Telegram instead.",
             "Could not send the report. Try Telegram instead."),
            ("အစီရင်ခံစာ မပို့နိုင်ပါ။ အီးမေးလ် သို့မဟုတ် Telegram ဖြင့် ကြိုးစားကြည့်ပါ။",
             "အစီရင်ခံစာ မပို့နိုင်ပါ။ Telegram ဖြင့် ကြိုးစားကြည့်ပါ။"),
            ("Open the support bot and tap Start",
             "Open GC IT Solutions on Telegram (@Arcade2028)"),
            ("ထောက်ပံ့ရေး ဘော့ကိုဖွင့်ပြီး Start ကို နှိပ်ပါ",
             "Telegram တွင် GC IT Solutions (@Arcade2028) ကို ဖွင့်ပါ"),
            ('"openBotButton": "Open bot"', '"openBotButton": "Open Telegram"'),
            ('"openBotButton": "ဘော့ဖွင့်ရန်"', '"openBotButton": "Telegram ဖွင့်ရန်"'),
            ("Attach the report in the bot chat and send it",
             "Attach the report in the chat and send it"),
            ("ဘော့စကားပြောခန်းတွင် အစီရင်ခံစာကို တွဲပြီး ပို့ပါ",
             "စကားပြောခန်းတွင် အစီရင်ခံစာကို တွဲပြီး ပို့ပါ"),
            ("Private: only the GC Bridge support team sees the report.",
             "Private: only GC IT Solutions sees the report."),
            ("Private: only the GC Bridge team reads the report.",
             "Private: only GC IT Solutions reads the report."),
        ):
            updated = updated.replace(old, new)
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
        elif new not in text and "Icons.power_settings_new_rounded" not in text:
            # Design B (4g) replaces the connect-button logo face with a
            # power icon, so on a re-run that face is the applied state.
            fail(f"logo anchor not found in {rel}")

    # 4f. Customer lockdown: after first-launch activation-code entry, customers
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
    # GC: button back to activation-code entry to replace the code
    # (activation-code-only since 2026-12-20; no link/key paste).
    text = text.replace("title: 'Key အသစ် ထည့်မယ်'", "title: 'New activation code'")
    text = text.replace("title: 'Activation code အသစ် ထည့်မယ်'", "title: 'New activation code'")
    if text.count("title: 'New activation code'") > 1:
        text, _ = re.subn(
            r"          SettingsSection\(\n            title: 'New activation code',\n"
            r"            icon: Icons\.key_rounded,\n"
            r"            subtitle: const Text\('Activation code အသစ် ထည့်ရန်'\),\n"
            r"            onTap: \(\) => context\.go\('/intro\?replace=1'\),\n"
            r"          \),\n",
            "", text, count=1)
    text = text.replace(
        "subtitle: const Text('Activation code / Subscription link အသစ် ထည့်ရန်')",
        "subtitle: const Text('Enter a new activation code')")
    if "New activation code" not in text and "GcNewCodeTile" not in text:
        text, n = re.subn(
            r"(      body: ListView\(\n        children: \[\n)",
            r"\1          SettingsSection(\n"
            r"            title: 'New activation code',\n"
            r"            icon: Icons.key_rounded,\n"
            r"            subtitle: const Text('Enter a new activation code'),\n"
            r"            onTap: () => context.go('/intro?replace=1'),\n"
            r"          ),\n",
            text, count=1)
        if n != 1:
            fail("settings replace-code anchor not found")
    settings.write_text(text, encoding="utf-8")

    # About: Source code (GC repo) + Telegram support (@Arcade2028) only;
    # remove Terms / Privacy (Hiddify website links). The upstream
    # report-a-problem tile (Hiddify email/bot dialog) becomes a Burmese
    # GC support tile opening Telegram (English/Myanmar, 2026-12-20).
    about = fork / "lib/features/about/widget/about_page.dart"
    text = about.read_text(encoding="utf-8")
    text = text.replace(
        "title: const Text('Help / Report a bug'),",
        "title: Text(Localizations.localeOf(context).languageCode == 'my' ? 'အကူအညီ / Bug report ရန်' : 'Help / Report a bug'),",
        1,
    )
    if "Help / Report a bug" not in text:
        text, n = re.subn(
            r"              ListTile\(\n                title: Text\(t\.pages\.about\.reportProblem\),.*?\n              \),\n",
            "              ListTile(\n"
            "                title: Text(Localizations.localeOf(context).languageCode == 'my' ? 'အကူအညီ / Bug report ရန်' : 'Help / Report a bug'),\n"
            "                subtitle: const Text('Telegram @Arcade2028'),\n"
            "                trailing: const Icon(Icons.send_rounded),\n"
            "                onTap: () async {\n"
            "                  await UriUtils.tryLaunch(Uri.parse(Constants.telegramChannelUrl));\n"
            "                },\n"
            "              ),\n",
            text, count=1, flags=re.S)
        if n != 1:
            # Already-patched fork: the old patch removed the tile outright,
            # so insert the support tile before Source code instead.
            tile = (
                "              ListTile(\n"
                "                title: Text(Localizations.localeOf(context).languageCode == 'my' ? 'အကူအညီ / Bug report ရန်' : 'Help / Report a bug'),\n"
                "                subtitle: const Text('Telegram @Arcade2028'),\n"
                "                trailing: const Icon(Icons.send_rounded),\n"
                "                onTap: () async {\n"
                "                  await UriUtils.tryLaunch(Uri.parse(Constants.telegramChannelUrl));\n"
                "                },\n"
                "              ),\n"
            )
            anchor = "              ListTile(\n                title: Text(t.pages.about.sourceCode),"
            if anchor not in text:
                fail("about reportProblem tile anchor not found")
            text = text.replace(anchor, tile + anchor, 1)
    for key in ("termsAndConditions", "privacyPolicy"):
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
    # Check for updates lives only in Settings (GC tile with feedback
    # dialog); remove the duplicate upstream tile inside About, plus its
    # now-unused listener/state/imports (2026-12-22, Myat).
    text, n = re.subn(
        r"      if \(appInfo\.release\.allowCustomUpdateChecker\)\n        ListTile\(\n          title: Text\(t\.pages\.about\.checkForUpdate\),.*?\n        \),\n",
        "", text, count=1, flags=re.S)
    if n != 1 and "checkForUpdate" in text:
        fail("about checkForUpdate tile anchor not found")
    text, n = re.subn(
        r"    final appUpdate = ref\.watch\(appUpdateNotifierProvider\);\n\n"
        r"    ref\.listen\(appUpdateNotifierProvider,.*?\n    \}\);\n\n",
        "", text, count=1, flags=re.S)
    if n != 1 and "appUpdateNotifierProvider" in text:
        fail("about appUpdate listener anchor not found")
    for imp, symbol in (
        ("import 'package:hiddify/core/model/failures.dart';\n", "presentShortError"),
        ("import 'package:hiddify/core/notification/in_app_notification_controller.dart';\n",
         "inAppNotificationControllerProvider"),
        ("import 'package:hiddify/core/router/dialog/dialog_notifier.dart';\n",
         "dialogNotifierProvider"),
        ("import 'package:hiddify/features/app_update/notifier/app_update_notifier.dart';\n",
         "appUpdateNotifierProvider"),
        ("import 'package:hiddify/features/app_update/notifier/app_update_state.dart';\n",
         "AppUpdateState"),
    ):
        # Only drop imports whose symbols no longer appear in the file.
        if imp in text and symbol not in text:
            text = text.replace(imp, "", 1)
    about.write_text(text, encoding="utf-8")

    # Bug report destinations: GC Telegram (@Arcade2028) + local save only.
    # Drop the Hiddify Sentry upload, bug@hiddify.com email and GitHub issue
    # options from the crash/report dialog picker (2026-12-20; Telegram
    # confirmed again 2026-12-22).
    crash = fork / "lib/features/crash_report/widget/crash_report_dialog.dart"
    text = crash.read_text(encoding="utf-8")
    for old in (
        "            if (DiagnosticsSender.available)\n"
        "              (channel: ReportChannel.hiddify, icon: Icons.cloud_upload_outlined, label: 'Hiddify'),\n",
        "            (channel: ReportChannel.email, icon: Icons.mail_outline_rounded, label: r.email),\n",
        "            (channel: ReportChannel.github, icon: Icons.code_rounded, label: 'GitHub'),\n",
    ):
        if old in text:
            text = text.replace(old, "", 1)
        elif "ReportChannel.email, icon" in text or "label: 'Hiddify'" in text:
            fail("crash report destination anchor not found")
    text = text.replace("'problem': 'Hiddify crashed: ${crash.headline}'",
                        "'problem': 'GC Bridge crashed: ${crash.headline}'")
    crash.write_text(text, encoding="utf-8")

    # Hard-coded upstream wordmark on the phone-import page (unreachable in
    # the locked-down build, but never show the upstream name to customers).
    replace(
        fork / "lib/features/profile/add/phone_import/phone_import_page.dart",
        '<span class="word">Hiddify</span>',
        '<span class="word">GC Bridge</span>',
        required=False,
    )

    # Config-editor protocol doc links: sing-box docs, never hiddify.com.
    replace(
        fork / "lib/features/profile/config_editor/model/field_docs.dart",
        "_ => Uri.parse('https://hiddify.com/${persian ? 'fa/' : ''}core/$doc/'),",
        "_ => Uri.parse('https://sing-box.sagernet.org/$doc/'),",
        required=False,
    )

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

    # Home: no "tap the profile to switch profiles" hint (customers have one
    # key and cannot switch profiles), and no masked server IP in the
    # active-proxy card (setup detail customers should not see).
    home_page = fork / "lib/features/home/widget/home_page.dart"
    text = home_page.read_text(encoding="utf-8")
    text = text.replace(
        "import 'package:hiddify/features/home/widget/switch_profile_hint.dart';\n", "")
    text = text.replace(
        "                              const SliverToBoxAdapter(child: SwitchProfileHint()),\n", "")
    if "SwitchProfileHint" in text:
        fail("switch-profile hint remains in home_page.dart")
    home_page.write_text(text, encoding="utf-8")

    active_card = fork / "lib/features/proxy/active/active_proxy_card.dart"
    text = active_card.read_text(encoding="utf-8")
    text = text.replace(
        "_IpSlot(connected ? server : null, boneWidth: 64, isFinal: card.chain.isUnblocker(), onLongPress: urlTest),",
        "const SizedBox.shrink(),")
    text = text.replace(
        "_ => _IpSlot(status == StepStatus.connected ? hop : null, boneWidth: 64, isFinal: card.chain.isExtraSecurity()),",
        "_ => const SizedBox.shrink(),")
    if "_IpSlot(" in text.split("class _IpSlot")[0]:
        fail("server IP slot remains in active_proxy_card.dart")
    active_card.write_text(text, encoding="utf-8")

    # Activation-code-only (2026-12-20): no in-app route may add an external
    # profile. Neutralize the add-profile sheets at the source so deep
    # links, the home widget, shortcut paste, opened config files and any
    # leftover button all become no-ops. Subscription sync of the imported
    # profile is untouched.
    sheets = fork / "lib/core/router/bottom_sheets/bottom_sheets_notifier.dart"
    text = sheets.read_text(encoding="utf-8")
    if "GC: add-profile disabled" not in text:
        for old in (
            "import 'package:hiddify/core/localization/translations.dart';\n",
            "import 'package:hiddify/core/router/dialog/dialog_notifier.dart';\n",
            "import 'package:hiddify/features/profile/add/add_profile_modal.dart';\n",
            "import 'package:hiddify/utils/link_parsers.dart';\n",
        ):
            if old not in text:
                fail(f"add-profile import anchor not found: {old[:50]}")
            text = text.replace(old, "", 1)
        start = text.index("  /// The host the deep link would actually fetch from")
        end = text.index("  Future<void> showProfilesOverview()")
        text = text[:start] + (
            "  // GC: add-profile disabled — activation code only.\n"
            "  Future<void> showAddProfile({String? url, bool triggeredByDeepLink = false, bool paste = false}) async {}\n"
            "\n"
            "  // GC: add-profile disabled — activation code only.\n"
            "  Future<void> showAddProfileFiles(List<ProfileFile> files) async {}\n"
            "\n"
        ) + text[end:]
        sheets.write_text(text, encoding="utf-8")
    if "AddProfileModal" in sheets.read_text(encoding="utf-8"):
        fail("add-profile modal surface remains")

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
    # No profile (e.g. profile deleted) -> back to the activation-code entry,
    # never an empty home where outside keys could be added.
    # No Profiles tab at ANY width (2026-12-26): the wide-layout rail
    # branch exposed the profiles list (share/edit/delete) on Linux and
    # Windows while mobile hid it. Customers have one activation-code
    # profile, so showProfilesAction is always false; the remaining
    # wide-layout rail branches go in 4o below.
    gc_show_profiles = (
        "    // GC Bridge: no Profiles tab at any width; Home/Settings only.\n"
        "    const showProfilesAction = false;"
    )
    if gc_show_profiles not in text:
        # Already-patched form (hasAnyProfile is declared earlier, above
        # the gcNeedsActivation block inserted below).
        old_patched = """    final bool showProfilesAction;
    if (isMobileBreakpoint == true) {
      showProfilesAction = false;
    } else {
      showProfilesAction = hasAnyProfile ?? false;
    }"""
        # Fresh upstream form (hasAnyProfile not declared yet).
        fresh = """    final bool showProfilesAction;
    if (isMobileBreakpoint == true) {
      showProfilesAction = false;
    } else {
      showProfilesAction = ref.watch(hasAnyProfileProvider).value ?? false;
    }"""
        if old_patched in text:
            text = text.replace(old_patched, gc_show_profiles, 1)
        elif fresh in text:
            text = text.replace(
                fresh,
                "    final hasAnyProfile = ref.watch(hasAnyProfileProvider).value;\n"
                + gc_show_profiles,
                1,
            )
        else:
            fail("showProfilesAction anchor not found in routing_config_notifier.dart")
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
    # Either form counts as applied: the gcNeedsActivation block below
    # rewrites the hasAnyProfile form, so on a re-run only that form is
    # present and the branch must not be inserted a second time.
    if ("hasAnyProfile == false) {\n          return '/intro';" not in text
            and "gcNeedsActivation) {\n          return '/intro';" not in text):
        text = text.replace(
            """        } else if (url != null && isHomeWidgetLink(Uri.parse(url))) {""",
            """        } else if (hasAnyProfile == false) {
          return '/intro';
        } else if (url != null && isHomeWidgetLink(Uri.parse(url))) {""",
            1,
        )
    if ("hasAnyProfile == false) {\n          return '/intro';" not in text
            and "gcNeedsActivation) {\n          return '/intro';" not in text):
        fail("no-profile redirect anchor not found")
    # Expired / out-of-traffic / long-broken subscription also returns to the
    # activation screen so a fresh activation code can be entered.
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

    # 4g. Design B (light clean) + dark variant. Brand blue in both modes;
    # the system dynamic color scheme is ignored so GC Bridge always looks like
    # GC Bridge. Light: soft blue-white scaffold, white rounded cards. Dark:
    # deep navy scaffold/cards (true-black mode still honoured). The existing
    # Settings > General theme-mode choice (system/light/dark/black) drives it.
    app_theme = fork / "lib/core/theme/app_theme.dart"
    replace(
        app_theme,
        """  ThemeData lightTheme(ColorScheme? lightColorScheme) {
    final ColorScheme scheme = lightColorScheme ?? ColorScheme.fromSeed(seedColor: const Color(0xFF293CA0));
    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      fontFamily: fontFamily,
      fontFamilyFallback: fontFamilyFallback,
      extensions: const <ThemeExtension<dynamic>>{ConnectionButtonTheme.light},
    );
  }

  ThemeData darkTheme(ColorScheme? darkColorScheme) {
    final ColorScheme scheme =
        darkColorScheme ?? ColorScheme.fromSeed(seedColor: const Color(0xFF293CA0), brightness: Brightness.dark);
    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      scaffoldBackgroundColor: mode.trueBlack ? Colors.black : scheme.surface,
      fontFamily: fontFamily,
      fontFamilyFallback: fontFamilyFallback,
      extensions: const <ThemeExtension<dynamic>>{ConnectionButtonTheme.light},
    );
  }""",
        """  // GC Bridge brand blue (Design B). The passed system dynamic scheme is
  // deliberately unused: brand colors in light and dark alike.
  static const _brandBlue = Color(0xFF0B7FFF);

  ThemeData lightTheme(ColorScheme? _) => _gcTheme(Brightness.light);

  ThemeData darkTheme(ColorScheme? _) => _gcTheme(Brightness.dark);

  ThemeData _gcTheme(Brightness brightness) {
    final dark = brightness == Brightness.dark;
    final scheme = ColorScheme.fromSeed(seedColor: _brandBlue, brightness: brightness).copyWith(
      primary: dark ? const Color(0xFF4DA3FF) : _brandBlue,
      onPrimary: Colors.white,
      secondary: const Color(0xFF7C4DFF),
      surface: dark ? const Color(0xFF0D1830) : Colors.white,
      surfaceContainerLowest: dark ? const Color(0xFF0A1428) : Colors.white,
      surfaceContainerLow: dark ? const Color(0xFF12203D) : const Color(0xFFF2F7FF),
      surfaceContainer: dark ? const Color(0xFF16264A) : const Color(0xFFEAF2FF),
      surfaceContainerHigh: dark ? const Color(0xFF1B2E57) : const Color(0xFFE0EDFF),
      primaryContainer: dark ? const Color(0xFF123A6E) : const Color(0xFFDCEBFF),
      onPrimaryContainer: dark ? const Color(0xFFD6E7FF) : const Color(0xFF063A75),
      outlineVariant: dark ? const Color(0xFF2A3E66) : const Color(0xFFD7E6F7),
    );
    final scaffold = dark
        ? (mode.trueBlack ? Colors.black : const Color(0xFF081226))
        : const Color(0xFFF4F8FF);
    final cardShape = RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(24),
      side: BorderSide(color: scheme.outlineVariant),
    );
    return ThemeData(
      useMaterial3: true,
      brightness: brightness,
      colorScheme: scheme,
      scaffoldBackgroundColor: scaffold,
      canvasColor: scaffold,
      fontFamily: fontFamily,
      fontFamilyFallback: fontFamilyFallback,
      appBarTheme: AppBarThemeData(
        backgroundColor: Colors.transparent,
        foregroundColor: scheme.onSurface,
        elevation: 0,
        scrolledUnderElevation: 0,
        centerTitle: false,
      ),
      cardTheme: CardThemeData(
        color: scheme.surface,
        elevation: dark ? 0 : 2,
        shadowColor: _brandBlue.withValues(alpha: .18),
        surfaceTintColor: Colors.transparent,
        shape: cardShape,
        margin: EdgeInsets.zero,
      ),
      navigationBarTheme: NavigationBarThemeData(
        backgroundColor: dark ? const Color(0xFF0D1830) : Colors.white,
        elevation: dark ? 0 : 3,
        shadowColor: _brandBlue.withValues(alpha: .18),
        surfaceTintColor: Colors.transparent,
        indicatorColor: scheme.primaryContainer,
        indicatorShape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: _brandBlue,
          foregroundColor: Colors.white,
          minimumSize: const Size(0, 52),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        ),
      ),
      inputDecorationTheme: InputDecorationThemeData(
        filled: true,
        fillColor: scheme.surfaceContainerLow,
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: BorderSide(color: scheme.outlineVariant),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: BorderSide(color: scheme.outlineVariant),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _brandBlue, width: 2),
        ),
      ),
      extensions: const <ThemeExtension<dynamic>>{ConnectionButtonTheme.light},
    );
  }""",
    )

    # Connect-button state colors follow the brand blue.
    replace(
        fork / "lib/core/theme/theme_extensions.dart",
        "idleColor: Color(0xFF4a4d8b),",
        "idleColor: Color(0xFF0B7FFF),",
    )
    connect = fork / "lib/features/home/widget/connection_button.dart"
    text = connect.read_text(encoding="utf-8")
    text = text.replace("const Color(0xFF455FE9)", "const Color(0xFF0B7FFF)")
    # Design B face: solid blue circle, soft ring, white power icon. The
    # eclipse painter still draws its glow behind it; buttonColor carries
    # the state (blue idle/connecting, green connected, red failed).
    gc_face = (
        "child: useImage ? Padding(padding: const EdgeInsets.all(36), child: image.image()) : "
        "Padding(padding: const EdgeInsets.all(6), child: DecoratedBox(decoration: BoxDecoration("
        "shape: BoxShape.circle, "
        "gradient: LinearGradient(begin: Alignment.topLeft, end: Alignment.bottomRight, "
        "colors: [buttonColor, Color.lerp(buttonColor, const Color(0xFF7C4DFF), .4)!]), "
        "border: Border.all(color: buttonColor.withValues(alpha: .25), width: 3), "
        "boxShadow: [BoxShadow(color: buttonColor.withValues(alpha: .35), blurRadius: 24, offset: const Offset(0, 10))]), "
        "child: const Icon(Icons.power_settings_new_rounded, color: Colors.white, size: 46))),"
    )
    old_face = (
        "child: useImage ? Padding(padding: const EdgeInsets.all(36), child: image.image()) : "
        "Padding(padding: const EdgeInsets.all(14), child: ClipOval(child: "
        "Image.asset('assets/images/gc-logo.png', fit: BoxFit.cover))),"
    )
    # Migrate the earlier larger Design B face (62dp icon, 10dp ring).
    text = text.replace("width: 10), boxShadow:", "width: 3), boxShadow:")
    text = text.replace(
        "child: const Icon(Icons.power_settings_new_rounded, color: Colors.white, size: 62)))",
        "child: const Icon(Icons.power_settings_new_rounded, color: Colors.white, size: 46)))")
    text = text.replace(
        "child: const Icon(Icons.power_settings_new_rounded, color: Colors.white, size: 38)))",
        "child: const Icon(Icons.power_settings_new_rounded, color: Colors.white, size: 46)))")
    if old_face in text:
        text = text.replace(old_face, gc_face, 1)
    elif gc_face not in text:
        fail("connect-button face anchor not found")
    # GC home shows its own single status line (state colour, EN/MY), so the
    # button's built-in label is hidden to avoid duplicate "Connected" text.
    # The hint line (tap to retry / hold to stop) below it stays.
    for label_old in (
        "AnimatedText(label, style: theme.textTheme.titleMedium)",
        "AnimatedText(label, style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w600))",
    ):
        if label_old in text:
            text = text.replace(label_old, "const SizedBox.shrink()", 1)
            break
    else:
        if "const SizedBox.shrink(),\n            AnimatedSwitcher(" not in text:
            fail("connect-button label anchor not found")
    text = text.replace(
        "import 'package:hiddify/core/widget/animated_text.dart';\n", "", 1)
    connect.write_text(text, encoding="utf-8")

    # Home: soft blue sky instead of the grey eclipse wash, roomier card.
    home = fork / "lib/features/home/widget/home_page.dart"
    text = home.read_text(encoding="utf-8")
    for old, new in (
        (
            """                        colors: [
                          Colors.white.withValues(alpha: .045),
                          Colors.white.withValues(alpha: .015),
                          Colors.white.withValues(alpha: 0),
                        ],""",
            """                        colors: [
                          const Color(0xFF0B7FFF).withValues(alpha: .14),
                          const Color(0xFF7C4DFF).withValues(alpha: .06),
                          const Color(0xFF7C4DFF).withValues(alpha: 0),
                        ],""",
        ),
        (
            """                        colors: [
                          Colors.white.withValues(alpha: .4),
                          Colors.white.withValues(alpha: .12),
                          Colors.white.withValues(alpha: 0),
                        ],""",
            """                        colors: [
                          const Color(0xFF0B7FFF).withValues(alpha: .12),
                          const Color(0xFF0B7FFF).withValues(alpha: .05),
                          const Color(0xFF0B7FFF).withValues(alpha: 0),
                        ],""",
        ),
        (
            "margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),",
            "margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),",
        ),
    ):
        if old in text:
            text = text.replace(old, new, 1)
        elif new not in text:
            fail(f"home Design B anchor not found: {old[:50]}")
    home.write_text(text, encoding="utf-8")

    # Server/profile card: rounder (24), soft shadow, bolder name. It already
    # shows the data-usage bar and remaining time/expiry from subInfo, so no
    # separate usage card or new provider is needed.
    replace(
        fork / "lib/core/model/constants.dart",
        "static const radius = Radius.circular(16);",
        "static const radius = Radius.circular(24);",
    )
    tile = fork / "lib/features/profile/widget/profile_tile.dart"
    text = tile.read_text(encoding="utf-8")
    for old, new in (
        (
            "side: profile.active ? BorderSide(color: theme.colorScheme.outline) : BorderSide.none,",
            "side: BorderSide(color: theme.colorScheme.outlineVariant),",
        ),
        ("elevation: profile.active ? 0 : 1,", "elevation: theme.brightness == Brightness.dark ? 0 : 2,"),
        (
            "style: theme.textTheme.titleMedium,",
            "style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w600),",
        ),
        (
            "return LinearProgressIndicator(value: ratio, borderRadius: BorderRadius.circular(16), minHeight: 6);",
            "return LinearProgressIndicator(\n"
            "      value: ratio,\n"
            "      borderRadius: BorderRadius.circular(16),\n"
            "      minHeight: 8,\n"
            "      color: const Color(0xFF0B7FFF),\n"
            "      backgroundColor: Theme.of(context).colorScheme.surfaceContainerHigh,\n"
            "    );",
        ),
    ):
        if old in text:
            text = text.replace(old, new, 1)
        elif new not in text:
            fail(f"profile tile Design B anchor not found: {old[:50]}")
    tile.write_text(text, encoding="utf-8")


    # 4h. Approved GC design (2026-12-20): bottom nav Home / Settings
    # (mobile; Usage tab removed 2026-12-21 as redundant — Home shows
    # plan/GB/expiry/days-left/speed), GC home page, 112dp connect
    # circle, English + Myanmar. Desktop branches stay upstream.
    btn = fork / "lib/features/home/widget/connection_button.dart"
    # 112dp: Myat asked slightly bigger again after the 92dp build #23.
    replace(btn, "static const _size = 92.0;", "static const _size = 112.0;", required=False)
    replace(btn, "static const _size = 148.0;", "static const _size = 112.0;", required=False)
    if "static const _size = 112.0;" not in btn.read_text(encoding="utf-8"):
        fail("connect-button size anchor not found")

    router = fork / "lib/core/router/go_router/routing_config_notifier.dart"
    text = router.read_text(encoding="utf-8")
    if "gc_pages.dart" not in text:
        text = text.replace(
            "import 'package:hiddify/features/home/widget/home_page.dart';",
            "import 'package:hiddify/features/activation/gc_pages.dart';\n"
            "import 'package:hiddify/features/home/widget/home_page.dart';",
            1,
        )
    # Mobile branches are Home / Settings only. Undo the Usage branch
    # inserted by earlier patch versions (removed 2026-12-21).
    text = text.replace("['home', 'usage', 'settings'][index]", "['home', 'settings'][index]", 1)
    text = text.replace("['home', 'usage', 'settings'].indexOf(name)", "['home', 'settings'].indexOf(name)", 1)
    text = text.replace(
        "builder: (_, _) => FocusScope(node: branchesScope['home'], child: const HomePage()),",
        "builder: (_, _) => FocusScope(node: branchesScope['home'], child: const GcHomePage()),",
        1,
    )
    text, _ = re.subn(
        r"            if \(isMobileBreakpoint\)\n"
        r"              StatefulShellBranch\(\n"
        r"                routes: <GoRoute>\[\n"
        r"                  GoRoute\(\n"
        r"                    name: 'usage',\n"
        r"                    path: '/usage',\n"
        r"                    builder: \(_, _\) => const GcUsagePage\(\),\n"
        r"                  \),\n"
        r"                \],\n"
        r"              \),\n",
        "",
        text,
        count=1,
    )
    if "GcUsagePage" in text or "'usage'" in text:
        fail("usage branch still present in router after removal")
    if "['home', 'settings'][index]" not in text:
        fail("mobile branch list anchor not found in router")
    router.write_text(text, encoding="utf-8")

    adaptive = fork / "lib/core/router/adaptive_layout/my_adaptive_layout.dart"
    text = adaptive.read_text(encoding="utf-8")
    # Two mobile destinations (Home / Settings); undo the three-tab
    # selectedIndex from the Usage-tab version.
    text = text.replace(
        "selectedIndex: navigationShell.currentIndex <= 2 ? navigationShell.currentIndex : 0,",
        "selectedIndex: navigationShell.currentIndex <= 1 ? navigationShell.currentIndex : 0,",
        1,
    )
    # Remove the Usage destination inserted by earlier patch versions.
    text, _ = re.subn(
        r"    if \(isMobileBreakpoint\) ShellRouteAction\(Icons\.data_usage_rounded, .*\n",
        "",
        text,
        count=1,
    )
    # Bottom-nav labels follow the chosen language (English / Myanmar).
    text = text.replace(
        "ShellRouteAction(Icons.home_rounded, isMobileBreakpoint ? 'Home' : t.pages.home.title),",
        "ShellRouteAction(Icons.home_rounded, isMobileBreakpoint ? (t.$meta.locale.languageCode == 'my' ? 'ပင်မ' : 'Home') : t.pages.home.title),",
        1,
    )
    text = text.replace(
        "ShellRouteAction(Icons.settings_rounded, isMobileBreakpoint ? 'Settings' : t.pages.settings.title),",
        "ShellRouteAction(Icons.settings_rounded, isMobileBreakpoint ? (t.$meta.locale.languageCode == 'my' ? 'ဆက်တင်' : 'Settings') : t.pages.settings.title),",
        1,
    )
    if "ပင်မ" not in text:
        text = text.replace(
            "    ShellRouteAction(Icons.power_settings_new_rounded, t.pages.home.title),",
            "    ShellRouteAction(Icons.home_rounded, isMobileBreakpoint ? (t.$meta.locale.languageCode == 'my' ? 'ပင်မ' : 'Home') : t.pages.home.title),",
            1,
        )
        text = text.replace(
            "    ShellRouteAction(Icons.settings_rounded, t.pages.settings.title),",
            "    ShellRouteAction(Icons.settings_rounded, isMobileBreakpoint ? (t.$meta.locale.languageCode == 'my' ? 'ဆက်တင်' : 'Settings') : t.pages.settings.title),",
            1,
        )
    if "data_usage_rounded" in text or "ပင်မ" not in text or "ဆက်တင်" not in text:
        fail("bottom-nav Home/Settings anchors not found in adaptive layout")
    adaptive.write_text(text, encoding="utf-8")

    # Settings GC cards: Language, Theme, Update server, Per-app proxy,
    # Auto-connect, Help, footer — above the upstream sections, which
    # stay reachable. GC tiles are widgets so their labels follow the
    # chosen language (English / Myanmar).
    settings = fork / "lib/features/settings/overview/settings_page.dart"
    text = settings.read_text(encoding="utf-8")
    if "gc_pages.dart" not in text:
        text = text.replace(
            "import 'package:hiddify/features/kill_switch/widget/kill_switch_page.dart';",
            "import 'package:hiddify/features/activation/gc_pages.dart';\n"
            "import 'package:hiddify/features/activation/gc_update.dart';\n"
            "import 'package:hiddify/features/common/general_pref_tiles.dart';\n"
            "import 'package:hiddify/features/kill_switch/widget/kill_switch_page.dart';",
            1,
        )
    if "gc_update.dart" not in text:
        text = text.replace(
            "import 'package:hiddify/features/activation/gc_pages.dart';",
            "import 'package:hiddify/features/activation/gc_pages.dart';\n"
            "import 'package:hiddify/features/activation/gc_update.dart';",
            1,
        )
    # Convert literal GC sections from earlier patch versions to widgets.
    for pattern, widget in (
        (r"          SettingsSection\(\n            title: 'New activation code',.*?\n          \),\n",
         "          const GcNewCodeTile(),\n"),
        (r"          SettingsSection\(\n            title: 'Per-app proxy',.*?\n          \),\n",
         "          const GcPerAppTile(),\n"),
        (r"          SettingsSection\(\n            title: 'Help / Report a bug',.*?\n          \),\n",
         "          const GcHelpTile(),\n"),
    ):
        text, _ = re.subn(pattern, widget, text, count=1, flags=re.S)
    # Collapse a duplicated replace-code tile from earlier patch runs.
    text = text.replace(
        "          const GcNewCodeTile(),\n          const GcLanguageTile(),\n          const GcNewCodeTile(),\n",
        "          const GcLanguageTile(),\n          const GcNewCodeTile(),\n",
        1,
    )
    if "GcLanguageTile" not in text:
        anchor = "          const GcNewCodeTile(),\n"
        if anchor not in text:
            fail("settings GC tiles anchor not found")
        text = text.replace(anchor, "          const GcLanguageTile(),\n" + anchor, 1)
    if "GcAutoConnectTile" not in text:
        anchor = "          const GcNewCodeTile(),\n"
        tiles = anchor + (
            "          const ThemeModePrefTile(),\n"
            "          const GcUpdateServerTile(),\n"
            "          const GcCheckUpdateTile(),\n"
            "          const GcPerAppTile(),\n"
            "          const GcAutoConnectTile(),\n"
            "          const GcHelpTile(),\n"
        )
        if anchor not in text:
            fail("settings GC tiles anchor not found")
        text = text.replace(anchor, tiles, 1)
    if "GcCheckUpdateTile" not in text:
        anchor = "          const GcUpdateServerTile(),\n"
        if anchor not in text:
            fail("settings update tile anchor not found")
        text = text.replace(
            anchor, anchor + "          const GcCheckUpdateTile(),\n", 1)
    if "GcSettingsFooter" not in text:
        anchor = (
            "            SettingsSection(\n"
            "              title: t.pages.about.title,\n"
            "              icon: Icons.info_rounded,\n"
            "              namedLocation: context.namedLocation('about'),\n"
            "            ),\n"
            "          ],\n"
        )
        if anchor not in text:
            fail("settings footer anchor not found")
        text = text.replace(anchor, anchor + "          const GcSettingsFooter(),\n", 1)
    settings.write_text(text, encoding="utf-8")

    # 4i. Language: English + Myanmar only (Myat, 2026-12-20). Default
    # follows the phone: Myanmar phone -> Myanmar, otherwise English.
    # The choice persists in the upstream "locale" preference, so
    # upstream advanced pages follow it too (upstream ships a partial
    # `my` locale; untranslated keys fall back to English).
    locale_prefs = fork / "lib/core/localization/locale_preferences.dart"
    text = locale_prefs.read_text(encoding="utf-8")
    # Undo the earlier English-force variant if present.
    text = text.replace(
        """  AppLocale build() {
    // GC Bridge is English-only (2026-12-20); ignore device/persisted locale.
    return AppLocale.en;
  }""",
        """  AppLocale build() {
    final persisted = ref.watch(sharedPreferencesProvider).requireValue.getString("locale");
    if (persisted == null) return AppLocaleUtils.findDeviceLocale();
    if (persisted == "zh") {
      return AppLocale.zhCn;
    }
    try {
      return AppLocale.values.byName(persisted);
    } catch (e) {
      loggy.error("error setting locale: [$persisted]", e);
      return AppLocale.en;
    }
  }""",
        1,
    )
    text = text.replace(
        """  Future<void> changeLocale(AppLocale value) async {
    // GC Bridge is English-only; never switch away from English.
    state = AppLocale.en;
    await ref.read(sharedPreferencesProvider).requireValue.setString("locale", AppLocale.en.name);
  }""",
        """  Future<void> changeLocale(AppLocale value) async {
    state = value;
    await ref.read(sharedPreferencesProvider).requireValue.setString("locale", value.name);
  }""",
        1,
    )
    if "GC Bridge offers English and Myanmar only" not in text:
        old_build = """  AppLocale build() {
    final persisted = ref.watch(sharedPreferencesProvider).requireValue.getString("locale");
    if (persisted == null) return AppLocaleUtils.findDeviceLocale();
    // keep backward compatibility with chinese after changing zh to zh_CN
    if (persisted == "zh") {
      return AppLocale.zhCn;
    }
    try {
      return AppLocale.values.byName(persisted);
    } catch (e) {
      loggy.error("error setting locale: [$persisted]", e);
      return AppLocale.en;
    }
  }"""
        if old_build not in text:
            # variant without the zh comment (restored above)
            old_build = old_build.replace("    // keep backward compatibility with chinese after changing zh to zh_CN\n", "")
        new_build = """  AppLocale build() {
    // GC Bridge offers English and Myanmar only (2026-12-20). Default:
    // Myanmar phone -> Myanmar, otherwise English.
    final persisted = ref.watch(sharedPreferencesProvider).requireValue.getString("locale");
    if (persisted == "my") return AppLocale.my;
    if (persisted == "en") return AppLocale.en;
    return AppLocaleUtils.findDeviceLocale() == AppLocale.my
        ? AppLocale.my
        : AppLocale.en;
  }"""
        if old_build not in text:
            fail("locale build anchor not found")
        text = text.replace(old_build, new_build, 1)
        old_change = """  Future<void> changeLocale(AppLocale value) async {
    state = value;
    await ref.read(sharedPreferencesProvider).requireValue.setString("locale", value.name);
  }"""
        new_change = """  Future<void> changeLocale(AppLocale value) async {
    // GC Bridge offers English and Myanmar only.
    final locale = value == AppLocale.my ? AppLocale.my : AppLocale.en;
    state = locale;
    await ref.read(sharedPreferencesProvider).requireValue.setString("locale", locale.name);
  }"""
        if old_change not in text:
            fail("locale changeLocale anchor not found")
        text = text.replace(old_change, new_change, 1)
    locale_prefs.write_text(text, encoding="utf-8")
    # Upstream language picker (General page): same two choices only.
    replace(
        fork / "lib/features/common/general_pref_tiles.dart",
        """final _localeOrder = [
  AppLocale.en,
  AppLocale.fa,
  ...AppLocale.values.where((e) => e != AppLocale.en && e != AppLocale.fa),
];""",
        """final _localeOrder = [
  AppLocale.en,
  AppLocale.my,
];""",
    )

    # 4j. Windows desktop (2026-12-21): exe name, window title/size,
    # version-resource strings, app + tray icons, installer metadata.
    # Core binaries hiddify-core.dll and HiddifyAdmin.exe (TUN elevation)
    # keep upstream names: the core DLL looks for HiddifyAdmin.exe by that
    # exact name. The proxy engine is renamed in 4l below. Tray +
    # auto-start already exist upstream
    # (tray_manager / launch_at_startup) and use Constants.appName.
    win_cmake = fork / "windows/CMakeLists.txt"
    replace(win_cmake, 'set(BINARY_NAME "Hiddify")', 'set(BINARY_NAME "GCBridge")')
    replace(win_cmake, "project(hiddify LANGUAGES CXX)", "project(gcbridge LANGUAGES CXX)")
    win_main = fork / "windows/runner/main.cpp"
    replace(win_main, 'L"HiddifyMutex"', 'L"GCBridgeMutex"')
    replace(win_main, 'FindWindowA(NULL, "Hiddify")', 'FindWindowA(NULL, "GC Bridge")')
    replace(win_main, 'SendAppLinkToInstance(L"Hiddify")', 'SendAppLinkToInstance(L"GC Bridge")')
    replace(win_main, 'window.Create(L"Hiddify", origin, size)',
            'window.Create(L"GC Bridge", origin, size)')
    replace(win_main, "Win32Window::Size size(1280, 720);",
            "Win32Window::Size size(1100, 760);")
    win_rc = fork / "windows/runner/Runner.rc"
    replace(win_rc, 'VALUE "CompanyName", "Hiddify"',
            'VALUE "CompanyName", "GC IT Solutions"')
    replace(win_rc, 'VALUE "FileDescription", "Hiddify"',
            'VALUE "FileDescription", "GC Bridge"')
    replace(win_rc, 'VALUE "LegalCopyright", "Copyright (C) 2023 Hiddify.com. All rights reserved."',
            'VALUE "LegalCopyright", "Copyright (C) GC IT Solutions. Based on Hiddify (GPL-3.0)."')
    replace(win_rc, 'VALUE "OriginalFilename", "Hiddify.exe"',
            'VALUE "OriginalFilename", "GCBridge.exe"')
    # Portable launcher (future zip layout): point at the renamed exe.
    launcher = fork / "windows/launcher/main.cpp"
    if launcher.is_file():
        replace(launcher, 'L"\\\\Hiddify.exe"', 'L"\\\\GCBridge.exe"', required=False)
        replace(launcher, 'L"Hiddify could not be started:', 'L"GC Bridge could not be started:',
                required=False)
        replace(launcher, 'MessageBoxW(nullptr, message.c_str(), L"Hiddify"',
                'MessageBoxW(nullptr, message.c_str(), L"GC Bridge"', required=False)
    # Installer metadata (fastforge exe target, if used later).
    exe_cfg = fork / "windows/packaging/exe/make_config.yaml"
    if exe_cfg.is_file():
        replace(exe_cfg, "publisher_name: Hiddify", "publisher_name: GC IT Solutions",
                required=False)
        replace(exe_cfg, "display_name: Hiddify", "display_name: GC Bridge", required=False)
        replace(exe_cfg, 'install_dir_name: "{autopf64}\\\\Hiddify"',
                'install_dir_name: "{autopf64}\\\\GC Bridge"', required=False)
    # Icons: GC logo for the exe and every tray state (one mark for all
    # states in v1; connected/disconnected still differ by tooltip/menu).
    ico = ROOT / "assets/gc-vpn-icon.ico"
    if not ico.is_file():
        encoded = ROOT / "assets/gc-vpn-icon.ico.b64"
        if not encoded.is_file():
            fail(f"missing {ico} and {encoded}")
        ico.write_bytes(base64.b64decode(encoded.read_text(encoding="utf-8")))
    shutil.copyfile(ico, fork / "windows/runner/resources/app_icon.ico")
    tray_dir = fork / "assets/images"
    for tray in tray_dir.glob("tray_icon*.ico"):
        shutil.copyfile(ico, tray)
    for tray in tray_dir.glob("tray_icon*.png"):
        shutil.copyfile(icon, tray)

    # 4k. Remove upstream desktop sidebar traffic widget (2026-12-21).
    # SideBarStatsOverview ("Show more/less", Live/Total traffic) sits in
    # the NavigationRail trailing slot on desktop breakpoints only and
    # duplicates the GC Home Download/Upload cards. Android (mobile
    # breakpoint, bottom nav) never shows it, so Home loses nothing.
    adaptive = fork / "lib/core/router/adaptive_layout/my_adaptive_layout.dart"
    replace(
        adaptive,
        """                          trailing: Breakpoint(context).isDesktop()
                              ? const Expanded(
                                  child: Align(
                                    alignment: Alignment.bottomCenter,
                                    child: SizedBox(width: 220, child: SideBarStatsOverview()),
                                  ),
                                )
                              : null,""",
        "                          // GC Bridge: no upstream traffic widget in rail",
    )
    replace(
        adaptive,
        "import 'package:hiddify/features/stats/widget/side_bar_stats_overview.dart';\n",
        "",
    )

    # 4l. Rename the Windows proxy engine HiddifyCoreEngine.exe ->
    # GCBridgeCore.exe (renamed from GCVPNCore.exe in 1.0.5).
    # Safe: only the app launches it, by the path in core_process.dart;
    # hiddify-core.dll contains no reference to the engine name (checked
    # in the v6.1.0 binary). NOT renamed: HiddifyAdmin.exe and
    # HiddifyCore.exe/HiddifyCli.exe -- the core DLL looks for
    # HiddifyAdmin.exe by exact name to install the TUN service
    # ("HiddifyAdmin.exe could not be found"), and the console launcher
    # is likewise located by name. The Windows service name
    # (HiddifyAdminBG) is hardcoded inside hiddify-core.dll and cannot
    # change without rebuilding the core. Task Manager's Processes tab
    # shows each helper's PE FileDescription, so the Windows workflow
    # rewrites those strings + icon to GC Bridge with rcedit after build.
    replace(
        win_cmake,
        """install(FILES "../hiddify-core/bin/HiddifyCoreEngine.exe" DESTINATION "${CMAKE_INSTALL_PREFIX}"
COMPONENT Runtime OPTIONAL)""",
        """install(FILES "../hiddify-core/bin/HiddifyCoreEngine.exe" DESTINATION "${CMAKE_INSTALL_PREFIX}"
COMPONENT Runtime OPTIONAL RENAME GCBridgeCore.exe)""",
    )
    replace(
        fork / "lib/hiddifycore/core_interface/core_process.dart",
        "path = p.join(directory, 'HiddifyCoreEngine.exe');",
        "path = p.join(directory, 'GCBridgeCore.exe');",
    )

    # 4m. Linux desktop (.deb amd64 only, 2026-12-26; target Linux Mint
    # Cinnamon / Ubuntu / Debian). Binary gc-bridge, package gc-bridge,
    # GTK application id me.gcworld.gcbridge. A fresh Linux install has no
    # upstream data to migrate, so a GC id is safe here (unlike the Android
    # applicationId, which must never change): the id is what GNOME/Cinnamon
    # match the window to the launcher by (g_set_prgname + StartupWMClass),
    # and path_provider keeps app data in ~/.local/share/<id>, so the id,
    # startup_wm_class and the purge cleanup below must all agree.
    # NOT renamed, core-internal names the bundled core creates/looks up by
    # exact name (same rule as HiddifyAdmin.exe on Windows): HiddifyCli and
    # lib/hiddify-core.so (linux/CMakeLists.txt install rules +
    # core_process.dart / core_interface_desktop_tun.dart launch them by
    # that path), the hiddify-killswitch nftables table and
    # /var/lib/hiddify-admin-bgservice (created by the elevated core
    # service; the .deb postrm must keep cleaning exactly those), and the
    # hiddify/clipboard + com.hiddify.app/hotkeys method channels (shared
    # with Dart). Tray icons are the PNGs already replaced in 4j, the tray
    # tooltip/menu use the renamed translations, and launch_at_startup
    # writes its autostart entry from the running executable, so both
    # follow the renamed binary with no extra patch.
    linux_cmake = fork / "linux/CMakeLists.txt"
    replace(linux_cmake, 'set(BINARY_NAME "hiddify")', 'set(BINARY_NAME "gc-bridge")')
    replace(linux_cmake, 'set(APPLICATION_ID "app.hiddify.com")',
            'set(APPLICATION_ID "me.gcworld.gcbridge")')
    linux_app = fork / "linux/my_application.cc"
    replace(linux_app, '#define ICON_NAME "hiddify"', '#define ICON_NAME "gc-bridge"')
    replace(linux_app, 'gtk_header_bar_set_title(header_bar, "Hiddify");',
            'gtk_header_bar_set_title(header_bar, "GC Bridge");')
    replace(linux_app, 'gtk_window_set_title(window, "Hiddify");',
            'gtk_window_set_title(window, "GC Bridge");')
    replace(linux_app, "gtk_window_set_default_size(window, 1280, 720);",
            "gtk_window_set_default_size(window, 1100, 760);")
    # Default to Flutter's software renderer. Upstream only picks it when
    # GTK cannot create a GL context, but on Mint in VMware the GL context
    # succeeds and Impeller then draws a blank white window (menu launch,
    # 2026-12-26; FLUTTER_LINUX_RENDERER=software rendered fine). GC Bridge's
    # UI is a simple two-tab screen, so software rendering's CPU cost is
    # acceptable and predictable on VMs and old GPUs alike; returning TRUE
    # also keeps the caller's Impeller-disable path. An explicitly set
    # FLUTTER_LINUX_RENDERER is still respected, so hardware rendering can
    # be re-enabled per launch for testing.
    replace(linux_app, """// Chooses Flutter's software renderer when GTK cannot give the window an OpenGL
// context. Flutter's view makes the same call when it is realized, and when it
// fails the view has no compositor and stays black: it does not fall back by
// itself. On Wayland with Mesa 26.3.1, GTK 3 fails with "No available
// configurations for the given pixel format", for hardware and software GL.
// The engine reads FLUTTER_LINUX_RENDERER when fl_view_new creates it, so this
// must run before that, on a realized window. A value the user set is kept.
// Returns whether the software renderer is used.
static gboolean use_software_renderer_without_opengl(GtkWindow *window)
{
  const gchar *renderer = g_getenv("FLUTTER_LINUX_RENDERER");
  if (renderer != nullptr)
    return g_strcmp0(renderer, "software") == 0;

  g_autoptr(GError) error = nullptr;
  g_autoptr(GdkGLContext) context = gdk_window_create_gl_context(
      gtk_widget_get_window(GTK_WIDGET(window)), &error);
  if (context != nullptr && gdk_gl_context_realize(context, &error))
    return FALSE;

  g_warning("OpenGL is not available (%s), so Flutter's software renderer is used",
            error != nullptr ? error->message : "unknown error");
  g_setenv("FLUTTER_LINUX_RENDERER", "software", TRUE);
  return TRUE;
}""", """// GC Bridge defaults to Flutter's software renderer: on Linux Mint in
// VMware, GTK creates a GL context successfully but Impeller then draws a
// blank white window, so upstream's probe-then-fall-back never triggers.
// The UI is simple enough that software rendering's CPU cost is fine, and
// it behaves the same on VMs and old GPUs. The engine reads
// FLUTTER_LINUX_RENDERER when fl_view_new creates it, so this must run
// before that. A value the user set explicitly is kept, so hardware
// rendering can still be requested per launch. Returns whether the
// software renderer is used (TRUE also disables Impeller in the caller).
static gboolean use_software_renderer_without_opengl(GtkWindow *window)
{
  (void)window;
  const gchar *renderer = g_getenv("FLUTTER_LINUX_RENDERER");
  if (renderer != nullptr)
    return g_strcmp0(renderer, "software") == 0;

  g_setenv("FLUTTER_LINUX_RENDERER", "software", TRUE);
  return TRUE;
}""")
    # Root-launch guard (2026-12-26): `sudo gc-bridge` runs the app with
    # HOME=/root, so activation/profile data lands in
    # /root/.local/share/me.gcworld.gcbridge and a later normal menu
    # launch asks for the activation code again (seen in the Mint VM
    # test). The app must run as the normal user; it asks for the
    # password itself (pkexec) when connecting. Refuse a sudo launch
    # before the app starts, with a dialog for menu/terminal launches
    # alike and stderr as the fallback when GTK cannot initialise
    # (e.g. no display access under sudo). A real root login (no
    # SUDO_USER, or SUDO_USER=root) is left alone.
    linux_main = fork / "linux/main.cc"
    replace(
        linux_main,
        """#include "my_application.h"

#include <cstring>

// The tray (tray_manager) uses libayatana-appindicator3, which warns on every start that it is
// deprecated in favour of libayatana-appindicator-glib. That library is not on Ubuntu 22.04 or
// Debian 12, so the tray stays on the old one and only this line is dropped; the library's other
// warnings (no session bus, no tray host) still show.
static void drop_appindicator_deprecation(const gchar *domain, GLogLevelFlags level, const gchar *message,
                                          gpointer data)
{
  if (message != nullptr && strstr(message, "libayatana-appindicator is deprecated") != nullptr)
    return;
  g_log_default_handler(domain, level, message, data);
}

int main(int argc, char** argv) {
  g_log_set_handler("libayatana-appindicator", G_LOG_LEVEL_WARNING, drop_appindicator_deprecation, nullptr);
  g_autoptr(MyApplication) app = my_application_new();
  return g_application_run(G_APPLICATION(app), argc, argv);
}
""",
        """#include "my_application.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>

// The tray (tray_manager) uses libayatana-appindicator3, which warns on every start that it is
// deprecated in favour of libayatana-appindicator-glib. That library is not on Ubuntu 22.04 or
// Debian 12, so the tray stays on the old one and only this line is dropped; the library's other
// warnings (no session bus, no tray host) still show.
static void drop_appindicator_deprecation(const gchar *domain, GLogLevelFlags level, const gchar *message,
                                          gpointer data)
{
  if (message != nullptr && strstr(message, "libayatana-appindicator is deprecated") != nullptr)
    return;
  g_log_default_handler(domain, level, message, data);
}

// GC Bridge must run as the normal user, never through sudo: under sudo
// HOME is /root, so the activation/profile data is written where a later
// normal launch cannot see it and the app asks for the activation code
// again. Connecting already asks for the password itself (pkexec), so a
// sudo launch gains nothing. A real root login (no SUDO_USER, or
// SUDO_USER=root) is not a sudo launch and is left alone.
static bool launched_with_sudo()
{
  if (geteuid() != 0)
    return false;
  const char *sudo_user = getenv("SUDO_USER");
  return sudo_user != nullptr && sudo_user[0] != '\\0' && strcmp(sudo_user, "root") != 0;
}

int main(int argc, char** argv) {
  if (launched_with_sudo()) {
    const char *message =
        "GC Bridge should not be run with sudo.\\n\\n"
        "Please open GC Bridge normally from the menu, without sudo. "
        "It will ask for your password itself when it connects.\\n\\n"
        "GC Bridge ကို sudo နဲ့ မဖွင့်ပါနဲ့။ Menu ကနေ ပုံမှန်ဖွင့်ပါ။ "
        "ချိတ်တဲ့အခါ password ကို app က တောင်းပါလိမ့်မယ်။";
    fprintf(stderr, "%s\\n", message);
    if (gtk_init_check(&argc, &argv)) {
      GtkWidget *dialog = gtk_message_dialog_new(nullptr, GTK_DIALOG_MODAL, GTK_MESSAGE_WARNING,
                                                 GTK_BUTTONS_OK, "%s", message);
      gtk_window_set_title(GTK_WINDOW(dialog), "GC Bridge");
      gtk_dialog_run(GTK_DIALOG(dialog));
      gtk_widget_destroy(dialog);
    }
    return 1;
  }
  g_log_set_handler("libayatana-appindicator", G_LOG_LEVEL_WARNING, drop_appindicator_deprecation, nullptr);
  g_autoptr(MyApplication) app = my_application_new();
  return g_application_run(G_APPLICATION(app), argc, argv);
}
""",
    )

    # Launcher icon: the .deb config below points at the GC logo copied in
    # 4e; also replace the upstream source icon in place, since pubspec
    # bundles it as an asset and other packaging configs reference it.
    shutil.copyfile(icon, fork / "assets/images/source/ic_launcher_border.png")

    deb_cfg = fork / "linux/packaging/deb/make_config.yaml"
    for old, new in (
        ("display_name: Hiddify", "display_name: GC Bridge"),
        ("package_name: hiddify", "package_name: gc-bridge"),
        # No GC support mailbox exists (support is Telegram @Arcade2028),
        # so the maintainer email is an obvious placeholder, never an
        # invented real-looking address. Change it if a mailbox is made.
        ("  name: hiddify\n  email: linux@hiddify.com",
         "  name: GC IT Solutions\n  email: gc-bridge@localhost"),
        ("icon: assets/images/source/ic_launcher_border.png",
         "icon: assets/images/gc-logo.png"),
        ("startup_wm_class: app.hiddify.com",
         "startup_wm_class: me.gcworld.gcbridge"),
        # Do not rely on fastforge for the /usr/bin symlink: upstream's
        # comment claimed fastforge adds its own symlink lines to postinst,
        # but the .deb built in CI (run #2, 2026-12-26) had no usr/bin entry
        # in its contents, so whether the link appears depends on the
        # fastforge version activated that day. Create/remove it ourselves
        # below (ln -sf / rm -f are idempotent if fastforge also does it).
        ("# fastforge puts its own /usr/bin/hiddify symlink lines before these, outside any case.",
         "# GC Bridge creates the /usr/bin/gc-bridge symlink itself in the\n"
         "# postinstall script below; do not rely on fastforge adding one\n"
         "# (the CI-built .deb had no usr/bin entry in its contents)."),
        # Per-user AppImage launchers would hide the system gc-bridge.desktop;
        # GC Bridge ships no AppImage, but keep the cleanup for the new name.
        ("for desktop in /home/*/.local/share/applications/hiddify.desktop /root/.local/share/applications/hiddify.desktop; do",
         "for desktop in /home/*/.local/share/applications/gc-bridge.desktop /root/.local/share/applications/gc-bridge.desktop; do"),
        # /usr/bin/gc-bridge -> /opt/gc-bridge/gc-bridge on every configure
        # (install, upgrade, reconfigure), so `gc-bridge` works from a
        # terminal and the desktop entry's Exec resolves.
        ("""    case "$1" in
      configure)
        for desktop in /home/*/.local/share/applications/gc-bridge.desktop""",
         """    case "$1" in
      configure)
        ln -sf /opt/gc-bridge/gc-bridge /usr/bin/gc-bridge
        for desktop in /home/*/.local/share/applications/gc-bridge.desktop"""),
        # Remove the symlink on remove|purge only. On upgrade it stays:
        # the target path is unchanged and the new postinst recreates it
        # with ln -sf anyway, so there is no window without the link.
        ("""    case "$1" in
      remove|purge)
        if command -v nft""",
         """    case "$1" in
      remove|purge)
        rm -f /usr/bin/gc-bridge
        if command -v nft"""),
        ("# removed only on purge. The app keeps it in ~/.local/share/app.hiddify.com, or in\n# ~/.local/share/hiddify when an older version made that one first (path_provider's fallback).",
         "# removed only on purge. The app keeps it in ~/.local/share/me.gcworld.gcbridge, or in\n# ~/.local/share/gc-bridge when path_provider's fallback made that one first."),
        ('rm -rf "$data_home/app.hiddify.com" "$data_home/hiddify"',
         'rm -rf "$data_home/me.gcworld.gcbridge" "$data_home/gc-bridge"'),
        # Keywords: no upstream/protocol names a customer could search by.
        ("""keywords:
  - Hiddify
  - Proxy
  - VPN
  - V2ray
  - Nekoray
  - Xray
  - Psiphon
  - OpenVPN""",
         """keywords:
  - GC Bridge
  - VPN
  - Proxy
  - Singapore"""),
        ("generic_name: Hiddify", "generic_name: VPN client"),
        # No scheme handlers: activation-code-only lockdown means a
        # hiddify://, v2ray:// or clash:// link must never open GC Bridge
        # to add a profile. Without the MimeType registration app_links
        # simply never delivers such links on Linux; the in-app deep-link
        # add-profile path is already a no-op (4f), so nothing breaks.
        ("""# app_links setup for Linux
# https://github.com/llfbandit/app_links/blob/master/doc/README_linux.md
supported_mime_type:
  - x-scheme-handler/hiddify
  - x-scheme-handler/v2ray
  - x-scheme-handler/v2rayn
  - x-scheme-handler/v2rayng
  - x-scheme-handler/clash
  - x-scheme-handler/clashmeta
  - x-scheme-handler/sing-box""",
         """# No supported_mime_type scheme handlers on purpose: GC Bridge is
# activation-code-only, so hiddify:// / v2ray:// / clash:// links must
# not open it to add a profile."""),
        ("metainfo: linux/packaging/app.hiddify.com.appdata.xml",
         "metainfo: linux/packaging/me.gcworld.gcbridge.appdata.xml"),
    ):
        replace(deb_cfg, old, new)
    # Dependencies stay upstream's (pkexec | policykit-1 for the TUN
    # password prompt, libgtk-3, libayatana-appindicator3-1 tray, GL libs):
    # they are system packages, not branding.

    # AppStream metainfo under the GC id; the upstream file goes so no
    # hiddify.com link or Hiddify name ships in the .deb. GPL-3.0 kept.
    (fork / "linux/packaging/app.hiddify.com.appdata.xml").unlink(missing_ok=True)
    (fork / "linux/packaging/me.gcworld.gcbridge.appdata.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- GC Bridge AppStream metadata (based on Hiddify, GPL-3.0) -->\n"
        '<component type="desktop-application">\n'
        "  <id>me.gcworld.gcbridge</id>\n"
        "  <metadata_license>CC0-1.0</metadata_license>\n"
        "  <project_license>GPL-3.0-only</project_license>\n"
        "\n"
        "  <name>GC Bridge</name>\n"
        "  <summary>Singapore VPN client by GC IT Solutions</summary>\n"
        "\n"
        "  <developer_name>GC IT Solutions</developer_name>\n"
        "  <update_contact>gc-bridge@localhost</update_contact>\n"
        "\n"
        "  <description>\n"
        "    <p>\n"
        "      GC Bridge is the Linux app for GC IT Solutions customers. "
        "Enter the activation code you received and connect to the "
        "Singapore server; no key or link handling is needed.\n"
        "    </p>\n"
        "    <p>\n"
        "      GC Bridge is a modified version of Hiddify, licensed under "
        "GPL-3.0. Support: Telegram @Arcade2028.\n"
        "    </p>\n"
        "  </description>\n"
        "\n"
        '  <launchable type="desktop-id">gc-bridge.desktop</launchable>\n'
        "\n"
        '  <icon type="stock">gc-bridge</icon>\n'
        "\n"
        "  <categories>\n"
        "    <category>Network</category>\n"
        "  </categories>\n"
        "\n"
        "  <keywords>\n"
        "    <keyword>GC Bridge</keyword>\n"
        "    <keyword>VPN</keyword>\n"
        "    <keyword>Proxy</keyword>\n"
        "    <keyword>Singapore</keyword>\n"
        "  </keywords>\n"
        "\n"
        '  <url type="homepage">https://it.gcworld.me/gc-vpn</url>\n'
        '  <url type="bugtracker">https://github.com/myatphonekhant472/GC-VPN/issues</url>\n'
        '  <url type="help">https://t.me/Arcade2028</url>\n'
        "\n"
        "  <provides>\n"
        "    <binary>gc-bridge</binary>\n"
        "  </provides>\n"
        "\n"
        "  <custom>\n"
        '    <value key="PackageName">gc-bridge</value>\n'
        '    <value key="Priority">optional</value>\n'
        '    <value key="Section">x11</value>\n'
        '    <value key="Essential">false</value>\n'
        "  </custom>\n"
        "</component>\n",
        encoding="utf-8",
    )

    # 4n. VPN-service TLS backport (2026-12-26). The bundled core 6.2.1
    # admin_bgservice serves TLS only, with a pinned self-signed
    # certificate at <service data dir>/control.crt (0644, beside
    # control.secret), but the pinned app snapshot still opened its
    # service channels with ChannelCredentials.insecure(): a normal
    # (non-sudo) Linux connect died on the 5s status timeout in
    # _applyServiceSystemProxy, and kill-switch/status probes on
    # _onServiceChannel silently never answered. Sudo masked it by
    # running TUN in-process. Upstream main fixed this with
    # service_credentials.dart + an isCertificate pin helper; backport
    # both verbatim and thread the certificate the same way upstream
    # does (installed service: readServiceCertificate(_dataDir), where
    # _dataDir is /var/lib/hiddify-admin-bgservice on Linux and
    # %PROGRAMDATA%\Hiddify\AdminBgService on Windows). No control.crt
    # (older core) falls back to insecure, so Windows on the old core is
    # unchanged and picks TLS up automatically when its core updates.
    # NOT backported: the AppImage service certificate (upstream threads
    # service.certificate from the service ready line). GC Bridge ships
    # no AppImage, so its channels keep the insecure fallback (null
    # below) exactly as before; do not read control.crt for it, that
    # certificate belongs to the installed service, not the AppImage's.
    (fork / "lib/hiddifycore/core_interface/service_credentials.dart").write_text(
        """import 'dart:convert';
import 'dart:io';

import 'package:grpc/grpc.dart';
import 'package:hiddify/hiddifycore/core_interface/mtls_channel_cred.dart';
import 'package:path/path.dart' as p;

/// The credentials of a channel to the VPN service: its own certificate [certificatePem] and no
/// other, so another program that took its port while it was down never gets the control secret or
/// the profile (hiddify-core v2/hcore/adminbgservice/certificate.go). Null for a service of a version
/// without one, which is replaced before the app connects.
ChannelCredentials serviceCredentials(String? certificatePem) {
  if (certificatePem == null) return const ChannelCredentials.insecure();
  return ChannelCredentials.secure(
    certificates: utf8.encode(certificatePem),
    authority: '127.0.0.1',
    // also asked where the system's TLS does not take a certificate for an address
    onBadCertificate: (certificate, _) => isCertificate(certificate, certificatePem),
  );
}

/// The certificate the installed service keeps in its [dataDirectory], where only an administrator
/// can write; null when there is none.
String? readServiceCertificate(String dataDirectory) {
  final file = File(p.join(dataDirectory, 'control.crt'));
  return file.existsSync() ? file.readAsStringSync() : null;
}
""",
        encoding="utf-8",
    )
    # The pin helper service_credentials.dart imports (upstream main;
    # reuses the snapshot's existing _pemBody/_pemToDer/_bytesEqual).
    replace(
        fork / "lib/hiddifycore/core_interface/mtls_channel_cred.dart",
        "import 'package:grpc/grpc.dart';\n"
        "\n"
        "/// mTLS credentials for the local hiddify-core gRPC server.",
        "import 'package:grpc/grpc.dart';\n"
        "\n"
        "/// Whether [certificate], which a server presented, is the one in [pem].\n"
        "bool isCertificate(X509Certificate certificate, String pem) {\n"
        "  if (MTLSChannelCredentials._bytesEqual(certificate.der, MTLSChannelCredentials._pemToDer(pem))) return true;\n"
        "  // macOS sometimes encodes the presented certificate again, so its DER bytes differ\n"
        "  final presented = MTLSChannelCredentials._pemBody(certificate.pem);\n"
        "  return presented.isNotEmpty && presented == MTLSChannelCredentials._pemBody(pem);\n"
        "}\n"
        "\n"
        "/// mTLS credentials for the local hiddify-core gRPC server.",
    )
    tun = fork / "lib/hiddifycore/core_interface/core_interface_desktop_tun.dart"
    # Guarded, not replace(): the new text contains the old import.
    if "service_credentials.dart" not in tun.read_text(encoding="utf-8"):
        replace(
            tun,
            "import 'package:hiddify/hiddifycore/core_interface/core_interface_desktop.dart';",
            "import 'package:hiddify/hiddifycore/core_interface/core_interface_desktop.dart';\n"
            "import 'package:hiddify/hiddifycore/core_interface/service_credentials.dart';",
        )
    # Installed service: certificate from the service data dir.
    replace(
        tun,
        "await _attachService(_servicePort, secret, options);",
        "await _attachService(_servicePort, secret, readServiceCertificate(_dataDir), options);",
    )
    # AppImage service: no certificate threaded (see above), insecure
    # fallback as before.
    replace(
        tun,
        "await _attachService(service.port, service.secret, options);",
        "await _attachService(service.port, service.secret, null, options);",
    )
    replace(
        tun,
        "Future<void> _attachService(int port, String secret, SingboxConfigOption options) async {",
        "Future<void> _attachService(int port, String secret, String? certificate, SingboxConfigOption options) async {",
    )
    replace(
        tun,
        """    _serviceChannel = ClientChannel(
      '127.0.0.1',
      port: port,
      options: const ChannelOptions(credentials: ChannelCredentials.insecure()),
    );""",
        """    _serviceChannel = ClientChannel(
      '127.0.0.1',
      port: port,
      options: ChannelOptions(credentials: serviceCredentials(certificate)),
    );""",
    )
    # Kill-switch/status/diagnostics probes: same certificate split.
    replace(
        tun,
        """    final int port;
    final String secret;
    if (_isAppImage) {""",
        """    final int port;
    final String secret;
    final String? certificate;
    if (_isAppImage) {""",
    )
    # Guarded, not replace(): the new text starts with the old line.
    if "certificate = null;" not in tun.read_text(encoding="utf-8"):
        replace(
            tun,
            "      port = service.port;\n",
            "      port = service.port;\n      certificate = null;\n",
        )
    replace(
        tun,
        "      port = _servicePort;\n    }",
        "      port = _servicePort;\n      certificate = readServiceCertificate(_dataDir);\n    }",
    )
    replace(
        tun,
        """    final channel = ClientChannel(
      '127.0.0.1',
      port: port,
      options: const ChannelOptions(credentials: ChannelCredentials.insecure()),
    );
    try {
      return await call(""",
        """    final channel = ClientChannel(
      '127.0.0.1',
      port: port,
      options: ChannelOptions(credentials: serviceCredentials(certificate)),
    );
    try {
      return await call(""",
    )
    # The only insecure service channel left must be the AppImage start
    # channel (service.port); anything else means a channel was missed.
    tun_text = tun.read_text(encoding="utf-8")
    if tun_text.count("ChannelCredentials.insecure()") != 1 or "port: service.port," not in tun_text:
        fail("unexpected insecure service channel remains in core_interface_desktop_tun.dart")

    # 4o. Wide-layout lockdown (2026-12-26): Home/Settings only at every
    # width, matching mobile. With showProfilesAction forced false (4f)
    # the rail still showed Connections/Logs/About on Linux/Windows.
    # Removing those branches is safe: Logs/About stay reachable on
    # mobile as Settings subroutes (their Settings tiles are already
    # mobile-only, so namedLocation('logs'/'about') is never evaluated
    # on wide layouts), Connections stays a mobile Home subroute (its
    # only button is mobile-gated, and GC Home replaces that page
    # anyway), and no other code navigates to the three names. Branch
    # indices then agree everywhere: getNameOfBranch/getIndexOfBranch,
    # the rail destinations and the shell branches are all
    # [home, settings], so resizing across the breakpoint no longer
    # changes the branch count either.
    router = fork / "lib/core/router/go_router/routing_config_notifier.dart"
    replace(
        router,
        """String getNameOfBranch(bool isMobileBreakpoint, bool showProfilesAction, int index) => isMobileBreakpoint
    ? ['home', 'settings'][index]
    : ['home', if (showProfilesAction) 'profiles', 'connections', 'settings', 'logs', 'about'][index];

int getIndexOfBranch(bool isMobileBreakpoint, bool showProfilesAction, String name) => isMobileBreakpoint
    ? ['home', 'settings'].indexOf(name)
    : ['home', if (showProfilesAction) 'profiles', 'connections', 'settings', 'logs', 'about'].indexOf(name);""",
        """// GC Bridge: Home/Settings branches only, at every width.
String getNameOfBranch(bool isMobileBreakpoint, bool showProfilesAction, int index) =>
    ['home', 'settings'][index];

int getIndexOfBranch(bool isMobileBreakpoint, bool showProfilesAction, String name) =>
    ['home', 'settings'].indexOf(name);""",
    )
    for branch in (
        """            if (!isMobileBreakpoint)
              StatefulShellBranch(
                routes: <GoRoute>[
                  GoRoute(
                    name: 'connections',
                    path: '/connections',
                    builder: (_, _) =>
                        FocusScope(node: branchesScope['connections'], child: const ConnectionsPage()),
                  ),
                ],
              ),
""",
        """            if (!isMobileBreakpoint) ...[
              StatefulShellBranch(
                routes: <GoRoute>[
                  GoRoute(
                    name: 'logs',
                    path: '/logs',
                    builder: (_, _) => FocusScope(node: branchesScope['logs'], child: const LogsPage()),
                  ),
                ],
              ),
              StatefulShellBranch(
                routes: <GoRoute>[
                  GoRoute(
                    name: 'about',
                    path: '/about',
                    builder: (_, _) => FocusScope(node: branchesScope['about'], child: const AboutPage()),
                  ),
                ],
              ),
            ],
""",
    ):
        text = router.read_text(encoding="utf-8")
        if branch in text:
            router.write_text(text.replace(branch, "", 1), encoding="utf-8")
        elif "path: '/connections'" in text or "path: '/logs'" in text or "path: '/about'" in text:
            fail("wide-layout branch anchor not found in routing_config_notifier.dart")
    adaptive = fork / "lib/core/router/adaptive_layout/my_adaptive_layout.dart"
    for action in (
        "    if (!isMobileBreakpoint) ShellRouteAction(Icons.swap_vert_rounded, t.pages.connections.title),\n",
        "    if (!isMobileBreakpoint) ShellRouteAction(Icons.description_rounded, t.pages.logs.title),\n",
        "    if (!isMobileBreakpoint) ShellRouteAction(Icons.info_rounded, t.pages.about.title),\n",
    ):
        text = adaptive.read_text(encoding="utf-8")
        if action in text:
            adaptive.write_text(text.replace(action, "", 1), encoding="utf-8")
        elif action.split("ShellRouteAction")[1].split(",")[0] in text:
            fail("wide-layout rail action anchor not found in my_adaptive_layout.dart")
    # Defense in depth: the profile actions menu (share/edit/delete/
    # unlock) must stay dead for every profile type, including a local
    # or recovered one, even if some surface reaches it again. The tile
    # already shows only the subscription-sync button (4f); this makes
    # the menu itself render its button with no menu behind it.
    replace(
        fork / "lib/features/profile/widget/profile_tile.dart",
        """  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final t = ref.watch(translationsProvider).requireValue;
    final lock = ref.watch(profileLockProvider(profile)).value ?? ProfileLock.open;""",
        """  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // GC Bridge: no share/edit/delete/unlock menu for any profile type.
    return builder(context, () {}, child);
    // ignore: dead_code
    final t = ref.watch(translationsProvider).requireValue;
    final lock = ref.watch(profileLockProvider(profile)).value ?? ProfileLock.open;""",
    )

    # 5. Activation feature source
    dest = fork / "lib/features/activation"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("activation_client.dart", "activation_page.dart", "activation_gate.dart", "gc_pages.dart", "gc_strings.dart", "gc_update.dart"):
        src = ROOT / "app-patch" / name
        if not src.is_file():
            fail(f"missing {src}")
        shutil.copyfile(src, dest / name)

    # 6. Wire the gate into routing: first launch (intro not completed)
    #    shows activation instead of the upstream intro page.
    router = fork / "lib/core/router/go_router/routing_config_notifier.dart"
    # Guarded, not replace(): the new text contains the old import, so
    # replace() would duplicate the gate import on a re-run.
    if "activation_gate.dart" not in router.read_text(encoding="utf-8"):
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
    notice = fork / "NOTICE-GC-BRIDGE.md"
    notice.write_text(
        "# GC Bridge\n\n"
        "GC Bridge (formerly GC VPN) is a modified version of Hiddify "
        "(https://github.com/hiddify/hiddify-app), licensed under GPL-3.0; "
        "see LICENSE.md. Modifications by GC IT Solutions: GC Bridge branding, "
        "applicationId me.gcworld.gcvpn, and an activation-code first-launch "
        "screen. Not endorsed by the Hiddify project. Corresponding source: "
        "the gc-vpn-app repository (patch + pinned upstream commit).\n",
        encoding="utf-8",
    )

    print(f"GC Bridge patch applied to {fork} (version {args.version})")


if __name__ == "__main__":
    main()
