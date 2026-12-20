// GC VPN redesigned Home / Usage pages (approved mockup 2026-12-20).
// English + Myanmar UI (GcStrings). Brand gradient blue -> purple, rounded cards, small
// central 112dp connect circle (upstream ConnectionButton, resized by patch;
// its built-in label is hidden so this page's status line is the only one).
// No IP/protocol is shown; plan/GB/expiry come from the real profile
// subscription info and the activation response stored in preferences.
import 'package:go_router/go_router.dart';
import 'package:hiddify/utils/uri_utils.dart';
import 'package:hiddify/core/model/constants.dart';
import 'package:hiddify/features/connection/model/connection_status.dart';
import 'package:hiddify/features/connection/notifier/connection_notifier.dart';
import 'package:hiddify/features/home/widget/connection_button.dart';
import 'package:hiddify/features/profile/model/profile_entity.dart';
import 'package:hiddify/features/profile/notifier/active_profile_notifier.dart';
import 'package:hiddify/features/profile/notifier/profile_notifier.dart';
import 'package:hiddify/features/proxy/active/active_proxy_notifier.dart';
import 'package:hiddify/features/stats/notifier/stats_notifier.dart';
import 'package:hooks_riverpod/hooks_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:hiddify/core/localization/locale_preferences.dart';
import 'package:hiddify/core/localization/translations.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'gc_strings.dart';

const gcBlue = Color(0xFF0B7FFF);
const gcPurple = Color(0xFF7C4DFF);
const gcGradient = LinearGradient(
  begin: Alignment.topLeft,
  end: Alignment.bottomRight,
  colors: [gcBlue, gcPurple],
);

String _gb(int bytes) => (bytes / (1024 * 1024 * 1024)).toStringAsFixed(1);
String _date(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

class _PlanData {
  const _PlanData({this.plan, this.expiresAt});
  final String? plan;
  final DateTime? expiresAt;
}

Future<_PlanData> _loadPlan() async {
  final prefs = await SharedPreferences.getInstance();
  final ms = prefs.getInt('gc_expires_at');
  return _PlanData(
    plan: prefs.getString('gc_plan'),
    expiresAt: ms == null ? null : DateTime.fromMillisecondsSinceEpoch(ms),
  );
}

Widget _card(BuildContext context, Widget child) {
  final theme = Theme.of(context);
  return Container(
    width: double.infinity,
    padding: const EdgeInsets.all(16),
    decoration: BoxDecoration(
      color: theme.colorScheme.surface,
      borderRadius: BorderRadius.circular(16),
      border: Border.all(color: theme.colorScheme.outlineVariant.withValues(alpha: .5)),
    ),
    child: child,
  );
}

Widget _progressBar(double ratio) {
  return ClipRRect(
    borderRadius: BorderRadius.circular(8),
    child: LinearProgressIndicator(
      value: ratio.clamp(0, 1),
      minHeight: 8,
      backgroundColor: gcBlue.withValues(alpha: .15),
      valueColor: const AlwaysStoppedAnimation(gcBlue),
    ),
  );
}

/// Plan / GB / expiry card shared by Home and Usage. Honest to real data:
/// GB only when the profile carries subscription info, expiry from the
/// activation response (or subscription info), plan name when known.
class GcPlanCard extends ConsumerWidget {
  const GcPlanCard({super.key, this.detailed = false});
  final bool detailed;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final s = GcStrings.of(context);
    final profile = ref.watch(activeProfileProvider).value;
    final info = profile is RemoteProfileEntity ? profile.subInfo : null;
    return FutureBuilder<_PlanData>(
      future: _loadPlan(),
      builder: (context, snap) {
        final plan = snap.data?.plan;
        final expires = snap.data?.expiresAt ??
            (info != null && !info.hasNoExpiry ? info.expire : null);
        final expired = expires != null && expires.isBefore(DateTime.now());
        final daysLeft = expires?.difference(DateTime.now()).inDays;
        return _card(
          context,
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      s.planName(plan),
                      style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                    ),
                  ),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: (expired ? theme.colorScheme.error : Colors.green).withValues(alpha: .15),
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Text(
                      expired ? s.expired : s.active,
                      style: TextStyle(
                        color: expired ? theme.colorScheme.error : Colors.green,
                        fontWeight: FontWeight.w600,
                        fontSize: 12,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              if (info != null && info.total > 0) ...[
                Text(s.gbUsed(_gb(info.consumption), _gb(info.total))),
                const SizedBox(height: 8),
                _progressBar(info.ratio),
                if (detailed) ...[
                  const SizedBox(height: 8),
                  Text(
                    s.gbRemaining(_gb(info.remainingBW < 0 ? 0 : info.remainingBW)),
                    style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.onSurfaceVariant),
                  ),
                ],
                const SizedBox(height: 12),
              ],
              if (expires != null)
                Text(
                  detailed && daysLeft != null && !expired
                      ? s.expiresDays(_date(expires), daysLeft)
                      : s.expires(_date(expires)),
                  style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.onSurfaceVariant),
                )
              else
                Text(
                  s.singaporeServer,
                  style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.onSurfaceVariant),
                ),
            ],
          ),
        );
      },
    );
  }
}

String _speed(int bytesPerSecond) {
  if (bytesPerSecond < 1024) return '$bytesPerSecond B/s';
  if (bytesPerSecond < 1024 * 1024) {
    return '${(bytesPerSecond / 1024).toStringAsFixed(1)} KB/s';
  }
  if (bytesPerSecond < 1024 * 1024 * 1024) {
    return '${(bytesPerSecond / (1024 * 1024)).toStringAsFixed(1)} MB/s';
  }
  return '${(bytesPerSecond / (1024 * 1024 * 1024)).toStringAsFixed(1)} GB/s';
}

Widget _statCard(
  BuildContext context, {
  required String label,
  required String value,
  String? subtitle,
}) {
  final theme = Theme.of(context);
  return Container(
    constraints: const BoxConstraints(minHeight: 92),
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: theme.colorScheme.surface,
      borderRadius: BorderRadius.circular(16),
      border: Border.all(color: theme.colorScheme.outlineVariant.withValues(alpha: .5)),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Text(
          label,
          style: theme.textTheme.bodySmall
              ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
        ),
        const SizedBox(height: 4),
        Text(
          value,
          style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold),
        ),
        if (subtitle != null) ...[
          const SizedBox(height: 2),
          Text(
            subtitle,
            style: theme.textTheme.bodySmall
                ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
          ),
        ],
      ],
    ),
  );
}

/// 2x2 Home stat grid below the plan card (approved mockup 2026-12-21):
/// live download/upload speed from the upstream stats stream (zero while
/// disconnected), real days left from the expiry, and the server card.
class GcHomeStats extends ConsumerWidget {
  const GcHomeStats({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = GcStrings.of(context);
    // Only the two speeds, so the grid rebuilds when they change, not on
    // every other field of the core's per-second status.
    final (downlink, uplink) = ref.watch(
      statsNotifierProvider.select((stats) {
        final info = stats.asData?.value;
        return info == null ? (0, 0) : (info.downlink.toInt(), info.uplink.toInt());
      }),
    );
    final profile = ref.watch(activeProfileProvider).value;
    final info = profile is RemoteProfileEntity ? profile.subInfo : null;
    return FutureBuilder<_PlanData>(
      future: _loadPlan(),
      builder: (context, snap) {
        final expires = snap.data?.expiresAt ??
            (info != null && !info.hasNoExpiry ? info.expire : null);
        int? daysLeft;
        if (expires != null) {
          final now = DateTime.now();
          final today = DateTime(now.year, now.month, now.day);
          final expiryDay = DateTime(expires.year, expires.month, expires.day);
          final days = expiryDay.difference(today).inDays;
          daysLeft = days < 0 ? 0 : days;
        }
        return Column(
          children: [
            Row(
              children: [
                Expanded(
                  child: _statCard(
                    context,
                    label: '↓ ${s.download}',
                    value: _speed(downlink),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _statCard(
                    context,
                    label: '↑ ${s.upload}',
                    value: _speed(uplink),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: _statCard(
                    context,
                    label: s.daysLeft,
                    value: daysLeft?.toString() ?? '—',
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _statCard(
                    context,
                    label: s.server,
                    value: 'Singapore',
                    subtitle: s.piHoleLine,
                  ),
                ),
              ],
            ),
          ],
        );
      },
    );
  }
}

/// Home support card (approved mockup 2026-12-21): opens Telegram.
class GcSupportCard extends StatelessWidget {
  const GcSupportCard({super.key});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = GcStrings.of(context);
    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: () => UriUtils.tryLaunch(Uri.parse('https://t.me/Arcade2028')),
        child: Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: theme.colorScheme.surface,
            gradient: LinearGradient(
              colors: [
                gcBlue.withValues(alpha: .22),
                gcPurple.withValues(alpha: .22),
              ],
            ),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: gcPurple.withValues(alpha: .35)),
          ),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      s.needHelp,
                      style: theme.textTheme.titleMedium
                          ?.copyWith(fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      'Telegram @Arcade2028',
                      style: theme.textTheme.bodySmall
                          ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right_rounded),
            ],
          ),
        ),
      ),
    );
  }
}

class GcHomePage extends ConsumerStatefulWidget {
  const GcHomePage({super.key});

  @override
  ConsumerState<GcHomePage> createState() => _GcHomePageState();
}

class _GcHomePageState extends ConsumerState<GcHomePage> {
  @override
  void initState() {
    super.initState();
    _maybeAutoConnect();
  }

  /// Auto-connect on app launch (Settings toggle, default off).
  Future<void> _maybeAutoConnect() async {
    final prefs = await SharedPreferences.getInstance();
    if (!(prefs.getBool('gc_auto_connect') ?? false)) return;
    // Give providers a moment to settle after launch.
    await Future<void>.delayed(const Duration(seconds: 1));
    if (!mounted) return;
    final status = ref.read(connectionNotifierProvider).value;
    final hasProfile = ref.read(activeProfileProvider).value != null;
    if (hasProfile && status is Disconnected) {
      await ref.read(connectionNotifierProvider.notifier).toggleConnection();
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = GcStrings.of(context);
    final status = ref.watch(connectionNotifierProvider).value;
    final proxy = ref.watch(activeProxyNotifierProvider).value;
    final delay = proxy?.urlTestDelay ?? 0;
    final (label, color) = switch (status) {
      Connected() => (s.connected, Colors.green),
      Connecting() || Waiting() || HotReloading() => (s.connecting, gcBlue),
      Disconnecting() => (s.disconnecting, gcBlue),
      NoAvailableProxies() => (s.noServer, theme.colorScheme.error),
      Disconnected(:final connectionFailure) => (
          connectionFailure != null ? s.connectionFailed : s.disconnected,
          connectionFailure != null ? theme.colorScheme.error : theme.colorScheme.onSurfaceVariant,
        ),
      null => (s.disconnected, theme.colorScheme.onSurfaceVariant),
    };
    final connected = status is Connected;
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 24),
          children: [
            Row(
              children: [
                ClipRRect(
                  borderRadius: BorderRadius.circular(10),
                  child: Image.asset('assets/images/gc-logo.png', width: 40, height: 40),
                ),
                const SizedBox(width: 12),
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('GC VPN',
                        style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold)),
                    Text('Singapore • Pi-hole',
                        style: theme.textTheme.bodySmall
                            ?.copyWith(color: theme.colorScheme.onSurfaceVariant)),
                  ],
                ),
              ],
            ),
            const SizedBox(height: 28),
            const Center(child: ConnectionButton()),
            const SizedBox(height: 8),
            Text(
              label,
              textAlign: TextAlign.center,
              style: theme.textTheme.titleLarge?.copyWith(color: color, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 4),
            Text(
              connected
                  ? (ConnectionConst.isValidDelay(delay) ? '$delay ms • ${s.secure}' : s.secure)
                  : s.tapToConnect,
              textAlign: TextAlign.center,
              style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.onSurfaceVariant),
            ),
            const SizedBox(height: 28),
            const GcPlanCard(),
            const SizedBox(height: 16),
            const GcHomeStats(),
            const SizedBox(height: 12),
            const GcSupportCard(),
          ],
        ),
      ),
    );
  }
}

class GcUsagePage extends ConsumerWidget {
  const GcUsagePage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final s = GcStrings.of(context);
    final profile = ref.watch(activeProfileProvider).value;
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 24),
          children: [
            Text(s.usageTitle, style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold)),
            const SizedBox(height: 20),
            const GcPlanCard(detailed: true),
            const SizedBox(height: 16),
            _card(
              context,
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(s.server, style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  Text(s.serverLine),
                  if (profile != null) ...[
                    const SizedBox(height: 4),
                    Text(
                      s.lastUpdated(_date(profile.lastUpdate)),
                      style: theme.textTheme.bodySmall
                          ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Settings toggle: connect automatically when the app launches.
/// Default off. (Android always-on VPN / boot start is a system setting.)
class GcAutoConnectTile extends StatefulWidget {
  const GcAutoConnectTile({super.key});

  @override
  State<GcAutoConnectTile> createState() => _GcAutoConnectTileState();
}

class _GcAutoConnectTileState extends State<GcAutoConnectTile> {
  bool? _enabled;

  @override
  void initState() {
    super.initState();
    SharedPreferences.getInstance().then((prefs) {
      if (mounted) setState(() => _enabled = prefs.getBool('gc_auto_connect') ?? false);
    });
  }

  @override
  Widget build(BuildContext context) {
    final s = GcStrings.of(context);
    return SwitchListTile(
      secondary: const Icon(Icons.power_settings_new_rounded),
      title: Text(s.autoConnect),
      subtitle: Text(s.autoConnectSub),
      value: _enabled ?? false,
      onChanged: _enabled == null
          ? null
          : (value) async {
              setState(() => _enabled = value);
              final prefs = await SharedPreferences.getInstance();
              await prefs.setBool('gc_auto_connect', value);
            },
    );
  }
}

/// Settings tile: refresh the server config (subscription sync).
class GcUpdateServerTile extends ConsumerWidget {
  const GcUpdateServerTile({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = GcStrings.of(context);
    final profile = ref.watch(activeProfileProvider).value;
    if (profile is! RemoteProfileEntity) return const SizedBox.shrink();
    final updating = ref.watch(updateProfileNotifierProvider(profile.id)).isLoading;
    return ListTile(
      leading: const Icon(Icons.sync_rounded),
      title: Text(s.updateServer),
      subtitle: Text(s.updateServerSub),
      trailing: updating
          ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
          : const Icon(Icons.chevron_right_rounded),
      onTap: updating
          ? null
          : () => ref.read(updateProfileNotifierProvider(profile.id).notifier).updateProfile(profile),
    );
  }
}

/// Settings footer card from the approved mockup.
class GcSettingsFooter extends StatelessWidget {
  const GcSettingsFooter({super.key});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = GcStrings.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(gradient: gcGradient, borderRadius: BorderRadius.circular(16)),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('GC IT Solutions',
                style: theme.textTheme.titleMedium
                    ?.copyWith(color: Colors.white, fontWeight: FontWeight.bold)),
            const SizedBox(height: 4),
            Text(s.footerLine, style: const TextStyle(color: Colors.white70)),
          ],
        ),
      ),
    );
  }
}


/// Settings tile: replace the activation code (Settings replace flow).
class GcNewCodeTile extends StatelessWidget {
  const GcNewCodeTile({super.key});
  @override
  Widget build(BuildContext context) {
    final s = GcStrings.of(context);
    return ListTile(
      leading: const Icon(Icons.key_rounded),
      title: Text(s.newCode),
      subtitle: Text(s.newCodeSub),
      trailing: const Icon(Icons.chevron_right_rounded),
      onTap: () => context.go('/intro?replace=1'),
    );
  }
}

/// Settings tile: per-app proxy (upstream app-based routing).
class GcPerAppTile extends StatelessWidget {
  const GcPerAppTile({super.key});
  @override
  Widget build(BuildContext context) {
    final s = GcStrings.of(context);
    return ListTile(
      leading: const Icon(Icons.apps_rounded),
      title: Text(s.perApp),
      subtitle: Text(s.perAppSub),
      trailing: const Icon(Icons.chevron_right_rounded),
      onTap: () => context.go(context.namedLocation('routingOptions')),
    );
  }
}

/// Settings tile: help / bug report via Telegram.
class GcHelpTile extends StatelessWidget {
  const GcHelpTile({super.key});
  @override
  Widget build(BuildContext context) {
    final s = GcStrings.of(context);
    return ListTile(
      leading: const Icon(Icons.send_rounded),
      title: Text(s.help),
      subtitle: const Text('Telegram @Arcade2028'),
      trailing: const Icon(Icons.chevron_right_rounded),
      onTap: () => UriUtils.tryLaunch(Uri.parse('https://t.me/Arcade2028')),
    );
  }
}

/// Settings tile: language — English / မြန်မာ only, persisted via the
/// upstream locale preference so advanced pages follow the same choice.
class GcLanguageTile extends ConsumerWidget {
  const GcLanguageTile({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = GcStrings.of(context);
    final locale = ref.watch(localePreferencesProvider);
    return ListTile(
      leading: const Icon(Icons.translate_rounded),
      title: Text(s.language),
      subtitle: Text(locale == AppLocale.my ? 'မြန်မာ' : 'English'),
      trailing: const Icon(Icons.chevron_right_rounded),
      onTap: () async {
        final selected = await showDialog<AppLocale>(
          context: context,
          builder: (dialogContext) => SimpleDialog(
            title: Text(s.language),
            children: [
              for (final option in const [AppLocale.en, AppLocale.my])
                ListTile(
                  title: Text(option == AppLocale.my ? 'မြန်မာ' : 'English'),
                  trailing: option == locale
                      ? const Icon(Icons.check_rounded, color: gcBlue)
                      : null,
                  onTap: () => Navigator.of(dialogContext).pop(option),
                ),
            ],
          ),
        );
        if (selected != null) {
          await ref.read(localePreferencesProvider.notifier).changeLocale(selected);
        }
      },
    );
  }
}

/// Keeps go_router import referenced for settings tiles inserted by patch.
void gcGoUsage(BuildContext context) => context.go('/usage');
