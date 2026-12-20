// GC VPN first-launch screen — original code for the GC VPN fork.
// Drop into the fork at: lib/features/activation/activation_page.dart
//
// Customers can either:
// 1. enter a GC activation code, which fetches their config from the backend; or
// 2. paste a subscription link (https://...), VLESS (vless://) or Outline (ss://) key directly.
//
// Both paths hand the config to Hiddify's existing profile importer.
import 'package:material_ui/material_ui.dart';

import 'activation_client.dart';

class ActivationPage extends StatefulWidget {
  const ActivationPage({
    super.key,
    required this.client,
    required this.onActivated,
    required this.onKeySubmitted,
    this.onBack,
  });

  final ActivationClient client;
  final Future<bool> Function(ActivationResult result) onActivated;
  final Future<bool> Function(String key) onKeySubmitted;

  /// Non-null only when opened from Settings to replace an existing key;
  /// first entry and the expired/broken gate pass null (no way back).
  final VoidCallback? onBack;

  @override
  State<ActivationPage> createState() => _ActivationPageState();
}

class _ActivationPageState extends State<ActivationPage> {
  final _codeController = TextEditingController();
  final _keyController = TextEditingController();
  bool _busy = false;
  String? _codeError;
  String? _keyError;

  static const _messages = {
    'invalid_code': 'Code မှားနေပါတယ်။ ပြန်စစ်ပြီး ထည့်ပါ။',
    'expired': 'သက်တမ်းကုန်သွားပါပြီ။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
    'revoked': 'ဒီ code ကို ပိတ်ထားပါတယ်။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
    'device_limit': 'Device အရေအတွက် ပြည့်သွားပါပြီ။',
    'network': 'Internet ချိတ်ဆက်မှု မရပါ။ ပြန်ကြိုးစားပါ။',
  };

  @override
  void dispose() {
    _codeController.dispose();
    _keyController.dispose();
    super.dispose();
  }

  Future<void> _submitCode() async {
    final code = _codeController.text.trim();
    if (code.isEmpty || _busy) return;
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
              'Config ထည့်လို့မရပါ။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
        );
      }
    } on ActivationException catch (e) {
      if (!mounted) return;
      setState(() => _codeError = _messages[e.code] ?? _messages['network']);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _submitKey() async {
    final key = _keyController.text.trim();
    if (key.isEmpty || _busy) return;
    if (!key.startsWith('vless://') &&
        !key.startsWith('ss://') &&
        !key.startsWith('https://') &&
        !key.startsWith('http://')) {
      setState(
        () => _keyError = 'Subscription link သို့မဟုတ် key အမှန် ထည့်ပါ။',
      );
      return;
    }
    setState(() {
      _busy = true;
      _keyError = null;
    });
    try {
      final imported = await widget.onKeySubmitted(key);
      if (!mounted) return;
      if (!imported) {
        setState(() => _keyError = 'Key မှားနေပါတယ်။ ပြန်စစ်ပြီး ထည့်ပါ။');
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _busyOrText(String text) {
    if (!_busy) return Text(text);
    return const SizedBox(
      height: 20,
      width: 20,
      child: CircularProgressIndicator(strokeWidth: 2),
    );
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: widget.onBack == null,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) widget.onBack?.call();
      },
      child: Scaffold(
        appBar: AppBar(
          automaticallyImplyLeading: false,
          leading: widget.onBack == null
              ? null
              : IconButton(
                  icon: const Icon(Icons.arrow_back),
                  onPressed: widget.onBack,
                ),
          title: const Text('GC VPN'),
        ),
        body: SafeArea(
          child: ListView(
            padding: const EdgeInsets.all(24),
            children: [
              const SizedBox(height: 24),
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
                controller: _codeController,
                textCapitalization: TextCapitalization.characters,
                autocorrect: false,
                decoration: InputDecoration(
                  hintText: 'GC-XXXX-XXXX',
                  border: const OutlineInputBorder(),
                  errorText: _codeError,
                ),
                onSubmitted: (_) => _submitCode(),
              ),
              const SizedBox(height: 16),
              SizedBox(
                height: 52,
                child: FilledButton(
                  onPressed: _busy ? null : _submitCode,
                  child: _busyOrText('Activate'),
                ),
              ),
              const SizedBox(height: 32),
              const Row(
                children: [
                  Expanded(child: Divider()),
                  Padding(
                    padding: EdgeInsets.symmetric(horizontal: 12),
                    child: Text('သို့မဟုတ်'),
                  ),
                  Expanded(child: Divider()),
                ],
              ),
              const SizedBox(height: 32),
              const Text(
                'Subscription Link / Key ထည့်ပါ',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 8),
              const Text(
                'GC IT Solutions က ပေးတဲ့ subscription link သို့မဟုတ် key ကို paste လုပ်ပါ။',
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 24),
              TextField(
                controller: _keyController,
                autocorrect: false,
                enableSuggestions: false,
                minLines: 3,
                maxLines: 5,
                decoration: InputDecoration(
                  hintText: 'https://... သို့မဟုတ် vless://...',
                  border: const OutlineInputBorder(),
                  errorText: _keyError,
                ),
              ),
              const SizedBox(height: 16),
              SizedBox(
                height: 52,
                child: OutlinedButton(
                  onPressed: _busy ? null : _submitKey,
                  child: _busyOrText('ထည့်မယ်'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
