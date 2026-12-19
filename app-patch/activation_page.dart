// GC VPN activation screen — original code for the GC VPN fork.
// Drop into the fork at: lib/features/activation/activation_page.dart
//
// Integration (one line in the fork): when activation succeeds, hand the
// fetched config to Hiddify's existing profile importer, which already
// parses vless:// and ss:// (Outline) links:
//
//   onActivated: (result) =>
//       ref.read(addProfileNotifierProvider.notifier).addClipboard(result.config)
//
// (addClipboard is defined in lib/features/profile/notifier/profile_notifier.dart
//  in upstream commit 397221b5ced7571f168b0337a879d485fcc1009b.)
import 'package:flutter/material.dart';

import 'activation_client.dart';

class ActivationPage extends StatefulWidget {
  const ActivationPage({
    super.key,
    required this.client,
    required this.onActivated,
  });

  final ActivationClient client;
  final void Function(ActivationResult result) onActivated;

  @override
  State<ActivationPage> createState() => _ActivationPageState();
}

class _ActivationPageState extends State<ActivationPage> {
  final _controller = TextEditingController();
  bool _busy = false;
  String? _error;

  static const _messages = {
    'invalid_code': 'Code မှားနေပါတယ်။ ပြန်စစ်ပြီး ထည့်ပါ။',
    'expired': 'သက်တမ်းကုန်သွားပါပြီ။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
    'revoked': 'ဒီ code ကို ပိတ်ထားပါတယ်။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
    'device_limit': 'Device အရေအတွက် ပြည့်သွားပါပြီ။',
    'network': 'Internet ချိတ်ဆက်မှု မရပါ။ ပြန်ကြိုးစားပါ။',
  };

  Future<void> _submit() async {
    final code = _controller.text.trim();
    if (code.isEmpty || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final result = await widget.client.activate(code);
      if (!mounted) return;
      widget.onActivated(result);
    } on ActivationException catch (e) {
      if (!mounted) return;
      setState(() => _error = _messages[e.code] ?? _messages['network']);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('GC VPN')),
      body: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'Activation Code ထည့်ပါ',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 8),
            const Text(
              'GC IT Solutions က ပေးတဲ့ code ကို ထည့်ပြီး Activate နှိပ်ပါ။',
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 24),
            TextField(
              controller: _controller,
              textCapitalization: TextCapitalization.characters,
              autocorrect: false,
              decoration: InputDecoration(
                hintText: 'GC-XXXX-XXXX',
                border: const OutlineInputBorder(),
                errorText: _error,
              ),
              onSubmitted: (_) => _submit(),
            ),
            const SizedBox(height: 16),
            FilledButton(
              onPressed: _busy ? null : _submit,
              child: _busy
                  ? const SizedBox(
                      height: 20,
                      width: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Text('Activate'),
            ),
          ],
        ),
      ),
    );
  }
}
