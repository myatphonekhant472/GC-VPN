// GC Bridge app update check (approved 2026-12-21).
// Asks the activation backend (activate.gcworld.me/v1/version) for the
// latest release instead of the GitHub API directly: the backend domain is
// reachable without another VPN and is not rate-limited per shared CGNAT
// IP. No silent auto-install — the customer taps Update, the file
// downloads in-app with progress, and they confirm in the installer.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:hiddify/utils/platform_utils.dart';
import 'package:hiddify/utils/uri_utils.dart';
import 'package:material_ui/material_ui.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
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
    // Each platform gets its own asset; Linux must not fall through to
    // the Android APK (it did before Linux support, 2026-12-26).
    final url =
        (PlatformUtils.isWindows
                ? data['windows_url']
                : PlatformUtils.isLinux
                ? data['linux_url']
                : data['android_url'])
            as String?;
    if (latest == null || url == null) return null;
    return GcUpdateInfo(latest: latest, downloadUrl: url);
  } catch (_) {
    return null;
  } finally {
    client.close(force: true);
  }
}


const _platform = MethodChannel('com.hiddify.app/platform');

enum _UpdatePhase { idle, downloading, installing, needsPermission, failed }

/// Download the update inside the app (with progress), then launch the
/// platform installer. Android uses the upstream install_apk channel
/// (FileProvider + unknown-sources permission flow); Windows runs the
/// downloaded Setup EXE; Linux opens the downloaded .deb with xdg-open
/// so the system installer handles the password. Any failure offers
/// the browser download page.
class _UpdateDialog extends StatefulWidget {
  const _UpdateDialog({required this.info});
  final GcUpdateInfo info;

  @override
  State<_UpdateDialog> createState() => _UpdateDialogState();
}

class _UpdateDialogState extends State<_UpdateDialog> {
  _UpdatePhase _phase = _UpdatePhase.idle;
  double? _progress;
  bool _cancelled = false;
  HttpClient? _client;
  File? _downloaded;

  Future<void> _snooze() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('gc_update_snooze_version', widget.info.latest);
    await prefs.setInt(
      'gc_update_snooze_until',
      DateTime.now().add(const Duration(days: 3)).millisecondsSinceEpoch,
    );
    if (mounted) Navigator.of(context).pop();
  }

  Future<void> _openBrowser() async {
    Navigator.of(context).pop();
    await UriUtils.tryLaunch(Uri.parse(widget.info.downloadUrl));
  }

  Future<File> _download() async {
    final dir = Directory(
      p.join((await getTemporaryDirectory()).path, 'updates'),
    );
    await dir.create(recursive: true);
    final name = PlatformUtils.isWindows
        ? 'GC-Bridge-Windows-Setup-${widget.info.latest}.exe'
        : PlatformUtils.isLinux
        ? 'GC-Bridge-Linux-${widget.info.latest}-amd64.deb'
        : 'gc-bridge-${widget.info.latest}.apk';
    final file = File(p.join(dir.path, name));
    final client = _client = HttpClient()
      ..connectionTimeout = const Duration(seconds: 15);
    final req = await client.getUrl(Uri.parse(widget.info.downloadUrl));
    final resp = await req.close();
    if (resp.statusCode < 200 || resp.statusCode > 299) {
      throw HttpException('HTTP ${resp.statusCode}');
    }
    final total = resp.contentLength;
    var received = 0;
    final sink = file.openWrite();
    try {
      await for (final chunk in resp) {
        if (_cancelled) throw const _UpdateCancelled();
        sink.add(chunk);
        received += chunk.length;
        if (mounted) {
          setState(
            () => _progress =
                total > 0 ? (received / total).clamp(0.0, 1.0) : null,
          );
        }
      }
    } finally {
      await sink.close();
    }
    if (total > 0 && received != total) {
      throw const HttpException('incomplete download');
    }
    return file;
  }

  Future<void> _install(File file) async {
    if (mounted) setState(() => _phase = _UpdatePhase.installing);
    if (PlatformUtils.isWindows) {
      await Process.start(file.path, const [], mode: ProcessStartMode.detached);
      if (mounted) Navigator.of(context).pop();
      return;
    }
    if (PlatformUtils.isLinux) {
      // Hand the .deb to the system installer (Mint/Ubuntu software
      // installer asks for the password itself); never install silently.
      // xdg-open failing (no handler) falls to the failed phase, which
      // offers the browser download page.
      final result = await Process.run('xdg-open', [file.path]);
      if (result.exitCode != 0) {
        throw ProcessException('xdg-open', [file.path], 'exit ${result.exitCode}');
      }
      if (mounted) Navigator.of(context).pop();
      return;
    }
    final started = await _platform.invokeMethod<String>(
      'install_apk',
      file.path,
    );
    if (!mounted) return;
    if (started == 'permission') {
      setState(() => _phase = _UpdatePhase.needsPermission);
    } else if (started == 'store') {
      setState(() => _phase = _UpdatePhase.failed);
    } else {
      Navigator.of(context).pop();
    }
  }

  Future<void> _start() async {
    _cancelled = false;
    setState(() {
      _phase = _UpdatePhase.downloading;
      _progress = null;
    });
    try {
      final file = _downloaded ??= await _download();
      if (_cancelled) return;
      await _install(file);
    } on _UpdateCancelled {
      if (mounted) setState(() => _phase = _UpdatePhase.idle);
    } catch (_) {
      _downloaded = null;
      if (mounted) setState(() => _phase = _UpdatePhase.failed);
    } finally {
      _client?.close(force: true);
      _client = null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = GcStrings.of(context);
    final busy =
        _phase == _UpdatePhase.downloading ||
        _phase == _UpdatePhase.installing;
    return PopScope(
      canPop: !busy,
      child: AlertDialog(
        title: Text(s.updateTitle),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(s.updateBody(widget.info.latest)),
            if (_phase == _UpdatePhase.downloading) ...[
              const SizedBox(height: 16),
              LinearProgressIndicator(value: _progress),
              const SizedBox(height: 6),
              Text(
                _progress == null
                    ? s.updateDownloading
                    : '${s.updateDownloading} ${(_progress! * 100).round()}%',
              ),
            ],
            if (_phase == _UpdatePhase.installing) ...[
              const SizedBox(height: 16),
              Text(s.updateInstalling),
            ],
            if (_phase == _UpdatePhase.needsPermission) ...[
              const SizedBox(height: 16),
              Text(s.updateAllowInstall),
            ],
            if (_phase == _UpdatePhase.failed) ...[
              const SizedBox(height: 16),
              Text(s.updateDownloadFailed),
            ],
          ],
        ),
        actions: switch (_phase) {
          _UpdatePhase.downloading => [
            TextButton(
              onPressed: () {
                _cancelled = true;
                _client?.close(force: true);
              },
              child: Text(s.cancel),
            ),
          ],
          _UpdatePhase.installing => const <Widget>[],
          _UpdatePhase.needsPermission => [
            TextButton(onPressed: _snooze, child: Text(s.updateLater)),
            FilledButton(onPressed: _start, child: Text(s.retry)),
          ],
          _UpdatePhase.failed => [
            TextButton(
              onPressed: _openBrowser,
              child: Text(s.openDownloadPage),
            ),
            FilledButton(onPressed: _start, child: Text(s.retry)),
          ],
          _UpdatePhase.idle => [
            TextButton(onPressed: _snooze, child: Text(s.updateLater)),
            FilledButton(onPressed: _start, child: Text(s.updateNow)),
          ],
        },
      ),
    );
  }
}

class _UpdateCancelled implements Exception {
  const _UpdateCancelled();
}

Future<void> _showUpdateDialog(BuildContext context, GcUpdateInfo info) {
  return showDialog<void>(
    context: context,
    builder: (_) => _UpdateDialog(info: info),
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
