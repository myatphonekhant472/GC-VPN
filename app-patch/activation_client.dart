// GC Bridge activation client — original code for the GC Bridge fork.
// Drop into the fork at: lib/features/activation/activation_client.dart
// No customer key is embedded in the app; the config is fetched per code.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

class ActivationResult {
  const ActivationResult({
    required this.config,
    required this.protocol,
    required this.plan,
    required this.expiresAt,
  });
  final String
  config; // vless:// / ss:// link, or the backend subscription-proxy URL
  // (activate.gcworld.me/v1/sub/...) handed to the profile importer. The
  // real panel subscription URL is never given to the app: some ISPs block
  // that domain, so importing spun forever unless another VPN was on.
  final String protocol;
  final String plan;
  final DateTime expiresAt;
}

class ActivationException implements Exception {
  const ActivationException(this.code);
  final String
  code; // invalid_code | expired | revoked | device_limit | network
  @override
  String toString() => 'ActivationException($code)';
}

class ActivationClient {
  ActivationClient({required this.baseUrl, required this.deviceId});

  /// e.g. https://activate.gcworld.me  (HTTPS only in production)
  final String baseUrl;

  /// Random per-install id, generated once and stored in app preferences.
  final String deviceId;

  static String newDeviceId() {
    final rnd = Random.secure();
    return List.generate(
      16,
      (_) => rnd.nextInt(256),
    ).map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  }

  Future<ActivationResult> activate(String code) async {
    final client = HttpClient()
      ..connectionTimeout = const Duration(seconds: 15);
    // Overall cap, not just connect: a stalled response must surface as a
    // network error instead of leaving the button spinning forever.
    const cap = Duration(seconds: 20);
    try {
      final req = await client
          .postUrl(Uri.parse('$baseUrl/v1/activate'))
          .timeout(cap);
      req.headers.contentType = ContentType.json;
      req.write(jsonEncode({'code': code.trim(), 'device_id': deviceId}));
      final resp = await req.close().timeout(cap);
      final body = await resp.transform(utf8.decoder).join().timeout(cap);
      final data = jsonDecode(body) as Map<String, dynamic>;
      if (resp.statusCode != 200) {
        throw ActivationException(data['error'] as String? ?? 'network');
      }
      // Prefer the proxy path on this same backend (import + updates only
      // ever talk to activate.gcworld.me); fall back to the config the
      // backend returned (direct key, or full proxy URL from a new backend
      // to an old app). Only a well-formed /v1/sub/ path is trusted.
      final subPath = data['subscription_path'] as String?;
      final config =
          (subPath != null &&
              RegExp(r'^/v1/sub/[A-Za-z0-9_-]+$').hasMatch(subPath))
          ? '$baseUrl$subPath'
          : data['config'] as String;
      return ActivationResult(
        config: config,
        protocol: data['protocol'] as String,
        plan: data['plan'] as String,
        expiresAt: DateTime.fromMillisecondsSinceEpoch(
          (data['expires_at'] as int) * 1000,
        ),
      );
    } on ActivationException {
      rethrow;
    } catch (_) {
      // Socket/TLS/timeout/non-JSON (e.g. a Cloudflare error page): all mean
      // "try again", and none may escape uncaught past the activation page.
      throw const ActivationException('network');
    } finally {
      client.close(force: true);
    }
  }
}
