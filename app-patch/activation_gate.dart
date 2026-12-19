// GC VPN activation gate — original code for the GC VPN fork.
// Drop into the fork at: lib/features/activation/activation_gate.dart
// Shown on first launch (replaces the upstream intro route): the customer
// enters an activation code, the fetched config is handed to Hiddify's
// existing profile importer (parses vless:// and ss://), then home opens.
import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:hiddify/core/preferences/general_preferences.dart';
import 'package:hiddify/features/profile/notifier/profile_notifier.dart';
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
    setState(() => _client = ActivationClient(baseUrl: gcActivateUrl, deviceId: deviceId!));
  }

  Future<void> _onActivated(ActivationResult result) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('gc_plan', result.plan);
    await prefs.setInt('gc_expires_at', result.expiresAt.millisecondsSinceEpoch);
    await ref.read(addProfileNotifierProvider.notifier).addClipboard(result.config);
    await ref.read(Preferences.introCompleted.notifier).update(true);
    if (mounted) context.go('/home');
  }

  @override
  Widget build(BuildContext context) {
    final client = _client;
    if (client == null) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    return ActivationPage(client: client, onActivated: _onActivated);
  }
}
