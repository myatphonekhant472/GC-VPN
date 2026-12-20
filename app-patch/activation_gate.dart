// GC VPN activation gate — original code for the GC VPN fork.
// Drop into the fork at: lib/features/activation/activation_gate.dart
// Shown on first launch (replaces the upstream intro route). The customer can
// enter an activation code or paste a VLESS/Outline key directly. Either
// config is handed to Hiddify's existing profile importer, then home opens.
import 'package:material_ui/material_ui.dart';
import 'package:go_router/go_router.dart';
import 'package:hiddify/core/preferences/general_preferences.dart';
import 'package:hiddify/features/profile/notifier/profile_notifier.dart';
import 'package:hiddify/features/profile/overview/profiles_notifier.dart';
import 'package:hooks_riverpod/hooks_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'activation_client.dart';
import 'activation_page.dart';

/// Compile-time backend URL, e.g.
/// flutter build apk --dart-define=GC_ACTIVATE_URL=https://activate.gcworld.me
const gcActivateUrl = String.fromEnvironment(
  'GC_ACTIVATE_URL',
  defaultValue: 'https://activate.gcworld.me',
);

class ActivationGate extends ConsumerStatefulWidget {
  const ActivationGate({super.key});

  @override
  ConsumerState<ActivationGate> createState() => _ActivationGateState();
}

class _ActivationGateState extends ConsumerState<ActivationGate> {
  ActivationClient? _client;

  @override
  void initState() {
    super.initState();
    _init();
  }

  Future<void> _init() async {
    final prefs = await SharedPreferences.getInstance();
    var deviceId = prefs.getString('gc_device_id');
    if (deviceId == null || deviceId.isEmpty) {
      deviceId = ActivationClient.newDeviceId();
      await prefs.setString('gc_device_id', deviceId);
    }
    if (!mounted) return;
    setState(
      () => _client = ActivationClient(
        baseUrl: gcActivateUrl,
        deviceId: deviceId!,
      ),
    );
  }

  Future<bool> _importAndOpen(String config) async {
    await ref.read(addProfileNotifierProvider.notifier).addClipboard(config);
    if (ref.read(addProfileNotifierProvider).hasError) return false;
    // Replace any expired/broken profile left from before.
    final profiles = ref.read(profilesNotifierProvider).value ?? const [];
    final stale = profiles.where((profile) => !profile.active).toList();
    if (stale.isNotEmpty) {
      await ref.read(profilesNotifierProvider.notifier).deleteProfiles(stale);
    }
    await ref.read(Preferences.introCompleted.notifier).update(true);
    if (mounted) context.go('/home');
    return true;
  }

  Future<bool> _onActivated(ActivationResult result) async {
    final imported = await _importAndOpen(result.config);
    if (!imported) return false;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('gc_plan', result.plan);
    await prefs.setInt(
      'gc_expires_at',
      result.expiresAt.millisecondsSinceEpoch,
    );
    return true;
  }

  Future<bool> _onKeySubmitted(String key) async {
    final imported = await _importAndOpen(key);
    if (!imported) return false;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('gc_plan', 'VPN Key');
    await prefs.remove('gc_expires_at');
    return true;
  }

  @override
  Widget build(BuildContext context) {
    final client = _client;
    if (client == null) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    // Back button only for the Settings replace flow with a profile to
    // return to; first entry / expired-broken gate get no way back.
    final isReplace =
        GoRouterState.of(context).uri.queryParameters['replace'] == '1';
    final hasProfile =
        (ref.watch(profilesNotifierProvider).value ?? const []).isNotEmpty;
    return ActivationPage(
      client: client,
      onActivated: _onActivated,
      onKeySubmitted: _onKeySubmitted,
      onBack: isReplace && hasProfile ? () => context.go('/home') : null,
    );
  }
}
