// GC Bridge first-launch screen — original code for the GC Bridge fork.
// Drop into the fork at: lib/features/activation/activation_page.dart
//
// Customers enter a GC activation code only (decision 2026-12-20): direct
// subscription-link / key paste was removed so device limits cannot be
// bypassed and other services' keys cannot be used in GC Bridge. The fetched
// config is handed to Hiddify's existing profile importer.
import 'dart:async';

import 'package:hiddify/utils/uri_utils.dart';
import 'package:material_ui/material_ui.dart';

import 'activation_client.dart';
import 'gc_strings.dart';

class ActivationPage extends StatefulWidget {
  const ActivationPage({
    super.key,
    required this.client,
    required this.onActivated,
    this.onBack,
  });

  final ActivationClient client;
  final Future<bool> Function(ActivationResult result) onActivated;

  /// Non-null only when opened from Settings to replace the existing code;
  /// first entry and the expired/broken gate pass null (no way back).
  final VoidCallback? onBack;

  @override
  State<ActivationPage> createState() => _ActivationPageState();
}

class _ActivationPageState extends State<ActivationPage> {
  final _codeController = TextEditingController();
  bool _busy = false;
  String? _codeError;

  @override
  void dispose() {
    _codeController.dispose();
    super.dispose();
  }

  Future<void> _submitCode() async {
    final code = _codeController.text.trim();
    if (code.isEmpty || _busy) return;
    if (code.contains('://')) {
      setState(() => _codeError = GcStrings.of(context).linkKeyError);
      return;
    }
    setState(() {
      _busy = true;
      _codeError = null;
    });
    try {
      final result = await widget.client.activate(code);
      if (!mounted) return;
      // Importing downloads the subscription and talks to the core; on
      // Windows that can stall for minutes (dead system proxy left by
      // another VPN, firewall silently dropping the core, subscription
      // server unreachable) — seen 2026-12-21 as a button spinning
      // forever with no error. Cap it and offer a retry instead. The
      // import itself is not cancelled: if it does finish late, the
      // gate still opens Home.
      final imported = await widget
          .onActivated(result)
          .timeout(const Duration(seconds: 60));
      if (!mounted) return;
      if (!imported) {
        setState(() => _codeError = GcStrings.of(context).configError);
      }
    } on ActivationException catch (e) {
      if (!mounted) return;
      setState(
        () => _codeError = GcStrings.of(context).activationError(e.code),
      );
    } on TimeoutException {
      if (!mounted) return;
      setState(
        () => _codeError = GcStrings.of(context).activationError('network'),
      );
    } catch (_) {
      // Never leave the customer with a silent failure or a stuck spinner.
      if (!mounted) return;
      setState(
        () => _codeError = GcStrings.of(context).activationError('network'),
      );
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = GcStrings.of(context);
    return PopScope(
      canPop: widget.onBack == null,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) widget.onBack?.call();
      },
      child: Scaffold(
        appBar: widget.onBack == null
            ? null
            : AppBar(
                automaticallyImplyLeading: false,
                leading: IconButton(
                  icon: const Icon(Icons.arrow_back),
                  onPressed: widget.onBack,
                ),
              ),
        body: SafeArea(
          child: ListView(
            padding: const EdgeInsets.fromLTRB(24, 48, 24, 24),
            children: [
              Center(
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(20),
                  child: Image.asset(
                    'assets/images/gc-logo.png',
                    width: 88,
                    height: 88,
                  ),
                ),
              ),
              const SizedBox(height: 20),
              Text(
                'GC Bridge',
                textAlign: TextAlign.center,
                style: theme.textTheme.headlineMedium?.copyWith(
                  fontWeight: FontWeight.bold,
                ),
              ),
              const SizedBox(height: 8),
              Text(
                s.activationHeading,
                textAlign: TextAlign.center,
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 32),
              TextField(
                controller: _codeController,
                textCapitalization: TextCapitalization.characters,
                autocorrect: false,
                textAlign: TextAlign.center,
                decoration: InputDecoration(
                  hintText: 'GC-XXXX-XXXX-XXXX',
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(16),
                  ),
                  errorText: _codeError,
                ),
                onSubmitted: (_) => _submitCode(),
              ),
              const SizedBox(height: 16),
              Container(
                height: 54,
                decoration: BoxDecoration(
                  gradient: const LinearGradient(
                    colors: [Color(0xFF0B7FFF), Color(0xFF7C4DFF)],
                  ),
                  borderRadius: BorderRadius.circular(16),
                ),
                child: FilledButton(
                  style: FilledButton.styleFrom(
                    backgroundColor: Colors.transparent,
                    shadowColor: Colors.transparent,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(16),
                    ),
                  ),
                  onPressed: _busy ? null : _submitCode,
                  child: _busy
                      ? const SizedBox(
                          height: 20,
                          width: 20,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        )
                      : Text(
                          s.getStarted,
                          style: TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                ),
              ),
              const SizedBox(height: 24),
              Card(
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(16),
                ),
                child: ListTile(
                  leading: const Icon(
                    Icons.send_rounded,
                    color: Color(0xFF0B7FFF),
                  ),
                  title: Text(s.noCode),
                  subtitle: const Text('Telegram @Arcade2028'),
                  trailing: const Icon(Icons.open_in_new_rounded),
                  onTap: () =>
                      UriUtils.tryLaunch(Uri.parse('https://t.me/Arcade2028')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
