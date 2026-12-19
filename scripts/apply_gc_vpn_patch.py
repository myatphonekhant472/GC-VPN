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
