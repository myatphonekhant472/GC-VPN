// GC VPN first-launch screen — original code for the GC VPN fork.
// Drop into the fork at: lib/features/activation/activation_page.dart
//
// Customers enter a GC activation code only (decision 2026-12-20): direct
// subscription-link / key paste was removed so device limits cannot be
// bypassed and other services' keys cannot be used in GC VPN. The fetched
// config is handed to Hiddify's existing profile importer.
import 'package:hiddify/utils/uri_utils.dart';
import 'package:material_ui/material_ui.dart';

import 'activation_client.dart';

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

  static const _messages = {
    'invalid_code': 'Invalid code. Please check it and try again.',
    'expired': 'Your subscription has expired. Please contact GC IT Solutions.',
    'revoked': 'This code has been disabled. Please contact GC IT Solutions.',
    'device_limit': 'Device limit reached.',
    'network': 'No internet connection. Please try again.',
  };

  @override
  void dispose() {
    _codeController.dispose();
    super.dispose();
  }

  Future<void> _submitCode() async {
    final code = _codeController.text.trim();
    if (code.isEmpty || _busy) return;
    if (code.contains('://')) {
      setState(
        () => _codeError =
            'That is a link/key. Please enter the activation code from GC IT Solutions.',
      );
      return;
    }
    setState(() {
      _busy = true;
      _codeError = null;
    });
    try {
      final result = await widget.client.activate(code);
      if (!mounted) return;
      final imported = await widget.onActivated(result);
      if (!mounted) return;
      if (!imported) {
        setState(
          () => _codeError =
              'Could not load your config. Please contact GC IT Solutions.',
        );
      }
    } on ActivationException catch (e) {
      if (!mounted) return;
      setState(() => _codeError = _messages[e.code] ?? _messages['network']);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }



  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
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
                  child: Image.asset('assets/images/gc-logo.png', width: 88, height: 88),
                ),
              ),
              const SizedBox(height: 20),
              Text(
                'GC VPN',
                textAlign: TextAlign.center,
                style: theme.textTheme.headlineMedium?.copyWith(fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 8),
              Text(
                'Enter your activation code to get started',
                textAlign: TextAlign.center,
                style: theme.textTheme.bodyMedium
                    ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
              ),
              const SizedBox(height: 32),
              TextField(
                controller: _codeController,
                textCapitalization: TextCapitalization.characters,
                autocorrect: false,
                textAlign: TextAlign.center,
                decoration: InputDecoration(
                  hintText: 'GC-XXXX-XXXX-XXXX',
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(16)),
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
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                  ),
                  onPressed: _busy ? null : _submitCode,
                  child: _busy
                      ? const SizedBox(
                          height: 20,
                          width: 20,
                          child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                        )
                      : const Text('Get Started',
                          style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                ),
              ),
              const SizedBox(height: 24),
              Card(
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                child: ListTile(
                  leading: const Icon(Icons.send_rounded, color: Color(0xFF0B7FFF)),
                  title: const Text("Don't have a code?"),
                  subtitle: const Text('Telegram @Arcade2028'),
                  trailing: const Icon(Icons.open_in_new_rounded),
                  onTap: () => UriUtils.tryLaunch(Uri.parse('https://t.me/Arcade2028')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
