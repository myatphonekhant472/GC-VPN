// GC Bridge app update check (approved 2026-12-21).
// Asks the activation backend (activate.gcworld.me/v1/version) for the
// latest release instead of the GitHub API directly: the backend domain is
// reachable without another VPN and is not rate-limited per shared CGNAT
// IP. No silent auto-install — the customer taps Update, the platform
// download/install flow opens, and they confirm there.
import 'dart:convert';
import 'dart:io';

import 'package:hiddify/utils/platform_utils.dart';
import 'package:hiddify/utils/uri_utils.dart';
import 'package:material_ui/material_ui.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'gc_strings.dart';

const _activateUrl = String.fromEnvironment(
  'GC_ACTIVATE_URL',
  defaultValue: 'https://activate.gcworld.me',
);

class GcUpdateInfo {
  const GcUpdateInfo({required this.latest, required this.downloadUrl});
  final String latest;
  final String downloadUrl;
}

/// Compare dotted numeric versions ("1.0.4" vs "1.0.3+4").
/// Returns >0 when [a] is newer than [b].
int gcCompareVersions(String a, String b) {
  List<int> parts(String v) => v
      .split('+')
      .first
      .split('-')
      .first
      .split('.')
      .map((p) => int.tryParse(p) ?? 0)
      .toList();
  final pa = parts(a);
  final pb = parts(b);
  for (var i = 0; i < pa.length || i < pb.length; i++) {
    final x = i < pa.length ? pa[i] : 0;
    final y = i < pb.length ? pb[i] : 0;
    if (x != y) return x.compareTo(y);
  }
  return 0;
}

/// Fetch latest version info; null on any failure (check stays silent).
Future<GcUpdateInfo?> _fetchLatest() async {
  final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
  try {
    final req = await client
        .getUrl(Uri.parse('$_activateUrl/v1/version'))
        .timeout(const Duration(seconds: 15));
    final resp = await req.close().timeout(const Duration(seconds: 15));
    if (resp.statusCode != 200) return null;
    final body = await resp.transform(utf8.decoder).join();
    final data = jsonDecode(body) as Map<String, dynamic>;
    final latest = data['latest'] as String?;
    final url =
        (PlatformUtils.isWindows ? data['windows_url'] : data['android_url'])
            as String?;
    if (latest == null || url == null) return null;
    return GcUpdateInfo(latest: latest, downloadUrl: url);
  } catch (_) {
    return null;
  } finally {
    client.close(force: true);
  }
}

Future<void> _showUpdateDialog(BuildContext context, GcUpdateInfo info) {
  final s = GcStrings.of(context);
  return showDialog<void>(
    context: context,
    builder: (dialogContext) => AlertDialog(
      title: Text(s.updateTitle),
      content: Text(s.updateBody(info.latest)),
      actions: [
        TextButton(
          onPressed: () async {
            // Later: snooze this version for 3 days, don't nag each launch.
            final prefs = await SharedPreferences.getInstance();
            await prefs.setString('gc_update_snooze_version', info.latest);
            await prefs.setInt(
              'gc_update_snooze_until',
              DateTime.now()
                  .add(const Duration(days: 3))
                  .millisecondsSinceEpoch,
            );
            if (dialogContext.mounted) Navigator.of(dialogContext).pop();
          },
          child: Text(s.updateLater),
        ),
        FilledButton(
          onPressed: () async {
            Navigator.of(dialogContext).pop();
            await UriUtils.tryLaunch(Uri.parse(info.downloadUrl));
          },
          child: Text(s.updateNow),
        ),
      ],
    ),
  );
}

/// Launch check: once per app start, silent unless a newer version exists
/// and it was not snoozed with "Later".
Future<void> gcCheckUpdateOnLaunch(BuildContext context) async {
  // Let the first frame settle so the dialog never fights navigation.
  await Future<void>.delayed(const Duration(seconds: 2));
  if (!context.mounted) return;
  final info = await _fetchLatest();
  if (info == null || !context.mounted) return;
  final current = (await PackageInfo.fromPlatform()).version;
  if (gcCompareVersions(info.latest, current) <= 0) return;
  final prefs = await SharedPreferences.getInstance();
  final snoozedVersion = prefs.getString('gc_update_snooze_version');
  final snoozeUntil = prefs.getInt('gc_update_snooze_until') ?? 0;
  if (snoozedVersion == info.latest &&
      DateTime.now().millisecondsSinceEpoch < snoozeUntil) {
    return;
  }
  if (context.mounted) await _showUpdateDialog(context, info);
}

/// Settings tile: manual "Check for updates" (ignores the Later snooze).
class GcCheckUpdateTile extends StatefulWidget {
  const GcCheckUpdateTile({super.key});

  @override
  State<GcCheckUpdateTile> createState() => _GcCheckUpdateTileState();
}

class _GcCheckUpdateTileState extends State<GcCheckUpdateTile> {
  bool _checking = false;
  String? _version;

  @override
  void initState() {
    super.initState();
    PackageInfo.fromPlatform().then((info) {
      if (mounted) setState(() => _version = info.version);
    });
  }

  Future<void> _showMessage(String message) {
    final s = GcStrings.of(context);
    return showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        content: Text(message),
        actions: [
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: Text(s.ok),
          ),
        ],
      ),
    );
  }

  Future<void> _check() async {
    // Manual check: always visible feedback, and ignores the Later snooze.
    // (A SnackBar alone was easy to miss behind the bottom navigation, and
    // a failed fetch used to look identical to "up to date".)
    setState(() => _checking = true);
    GcUpdateInfo? info;
    var current = _version ?? '';
    try {
      info = await _fetchLatest();
      current = (await PackageInfo.fromPlatform()).version;
    } catch (_) {
      info = null;
    }
    if (!mounted) return;
    setState(() {
      _checking = false;
      if (current.isNotEmpty) _version = current;
    });
    final s = GcStrings.of(context);
    if (info == null) {
      await _showMessage(s.updateCheckFailed);
    } else if (gcCompareVersions(info.latest, current) > 0) {
      await _showUpdateDialog(context, info);
    } else {
      await _showMessage(s.updateUpToDate(current));
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = GcStrings.of(context);
    return ListTile(
      leading: const Icon(Icons.system_update_rounded),
      title: Text(s.checkUpdate),
      subtitle: Text(
        _checking
            ? s.updateChecking
            : (_version == null ? '' : 'v$_version'),
      ),
      trailing: _checking
          ? const SizedBox(
              width: 20,
              height: 20,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          : const Icon(Icons.chevron_right_rounded),
      onTap: _checking ? null : _check,
    );
  }
}
