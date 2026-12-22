// GC Bridge UI strings — English + Myanmar (Myat, 2026-12-20).
// GC-owned surfaces only; upstream pages use the upstream `my` locale
// (partial — untranslated keys fall back to English via slang).
// Brand/technical terms (GC Bridge, Singapore, Pi-hole, Telegram, GB, ms)
// stay in English in both languages.
import 'package:material_ui/material_ui.dart';

class GcStrings {
  const GcStrings(this.my);
  final bool my;

  factory GcStrings.of(BuildContext context) =>
      GcStrings(Localizations.localeOf(context).languageCode == 'my');

  String _t(String en, String myText) => my ? myText : en;

  // Bottom navigation
  String get navHome => _t('Home', 'ပင်မ');
  String get navSettings => _t('Settings', 'ဆက်တင်');

  // Home status
  String get connected => _t('Connected', 'ချိတ်ဆက်ပြီး');
  String get disconnected => _t('Disconnected', 'မချိတ်ဆက်ရသေး');
  String get connecting => _t('Connecting…', 'ချိတ်ဆက်နေပါတယ်…');
  String get disconnecting => _t('Disconnecting…', 'ဖြတ်နေပါတယ်…');
  String get noServer => _t('No available server', 'Server မရှိပါ');
  String get connectionFailed => _t('Connection failed', 'ချိတ်ဆက်၍ မရပါ');
  String get secure => _t('Secure', 'လုံခြုံပါတယ်');
  String get tapToConnect => _t('Tap to connect', 'ချိတ်ဆက်ရန် နှိပ်ပါ');

  // Plan card
  String planName(String? plan) => plan == null || plan.isEmpty
      ? _t('GC Bridge Plan', 'GC Bridge အစီအစဉ်')
      : _t('$plan Plan', '$plan အစီအစဉ်');
  String get active => _t('Active', 'အသုံးပြုနိုင်');
  String get expired => _t('Expired', 'သက်တမ်းကုန်');
  String gbUsed(String used, String total) =>
      _t('$used GB used / $total GB', '$used GB သုံးပြီး / $total GB');
  String expires(String date) => _t('Expires: $date', 'သက်တမ်းကုန်ရက်: $date');
  String get singaporeServer => _t('Singapore server', 'Singapore server');
  String get server => _t('Server', 'Server');

  // Home stat / support cards (approved 2026-12-21)
  String get download => _t('Download', 'Download');
  String get upload => _t('Upload', 'Upload');
  String get daysLeft => _t('Days left', 'ကျန်ရက်');
  String get piHoleLine => _t(
        'Pi-hole • Fewer ads',
        'Pi-hole • ကြော်ငြာ လျော့နည်း',
      );
  String get needHelp => _t('Need help?', 'အကူအညီ လိုပါသလား?');

  // Settings GC tiles
  String get language => _t('Language', 'ဘာသာစကား');
  String get newCode => _t('New activation code', 'Activation code အသစ်');
  String get newCodeSub =>
      _t('Enter a new activation code', 'Activation code အသစ် ထည့်ရန်');
  String get perApp => _t('Per-app proxy', 'Per-app proxy');
  String get perAppSub => _t(
        'Choose apps to include or exclude',
        'App အလိုက် ပါဝင်/မပါဝင် ရွေးရန်',
      );
  String get autoConnect => _t('Auto-connect', 'အလိုအလျောက် ချိတ်ဆက်ရန်');
  String get autoConnectSub => _t(
        'Connect automatically when the app opens',
        'App ဖွင့်လိုက်သည်နှင့် အလိုအလျောက် ချိတ်ဆက်မည်',
      );
  String get updateServer => _t('Update server', 'Server update လုပ်ရန်');
  String get updateServerSub =>
      _t('Refresh your server config', 'Server config ကို အသစ်ပြန်ယူရန်');
  String get checkUpdate => _t('Check for updates', 'Update စစ်ရန်');
  String get updateTitle => _t('Update available', 'Update အသစ် ရှိပါတယ်');
  String updateBody(String version) => _t(
        'GC Bridge v$version is available. Tap Update to download it. '
            'Your activation code and settings stay as they are.',
        'GC Bridge v$version ထွက်ပါပြီ။ Download လုပ်ရန် Update ကို နှိပ်ပါ။ '
            'Activation code နဲ့ settings များ မပျက်ပါ။',
      );
  String get updateNow => _t('Update', 'Update လုပ်မည်');
  String get updateLater => _t('Later', 'နောက်မှ');
  String updateUpToDate(String version) => _t(
        "You're up to date (v$version).",
        'နောက်ဆုံး version (v$version) ကို သုံးနေပါတယ်။',
      );
  String get updateChecking => _t('Checking…', 'စစ်နေပါတယ်…');
  String get updateCheckFailed => _t(
        'Could not check for updates. Please check your internet '
            'connection and try again.',
        'Update စစ်၍ မရပါ။ Internet connection ကို စစ်ပြီး '
            'ထပ်ကြိုးစားပါ။',
      );
  String get ok => _t('OK', 'ဟုတ်ကဲ့');
  String get updateDownloading =>
      _t('Downloading update…', 'Update download လုပ်နေပါတယ်…');
  String get updateInstalling =>
      _t('Starting installer…', 'Installer စတင်နေပါတယ်…');
  String get updateAllowInstall => _t(
        'Please allow GC Bridge to install apps, then tap Update again.',
        'GC Bridge ကို app install ခွင့်ပြုပြီး Update ကို ထပ်နှိပ်ပါ။',
      );
  String get updateDownloadFailed => _t(
        'Download failed. You can try again or open the download page.',
        'Download မရပါ။ ထပ်ကြိုးစားပါ သို့မဟုတ် download page ကို ဖွင့်ပါ။',
      );
  String get cancel => _t('Cancel', 'မလုပ်တော့ပါ');
  String get retry => _t('Try again', 'ထပ်ကြိုးစားမည်');
  String get openDownloadPage =>
      _t('Open download page', 'Download page ဖွင့်မည်');
  String get help => _t('Help / Report a bug', 'အကူအညီ / Bug report ရန်');
  String get footerLine => _t(
        'Singapore • Pi-hole • Fewer ads',
        'Singapore • Pi-hole • ကြော်ငြာ လျော့နည်း',
      );

  // Activation screen
  String get activationHeading => _t(
        'Enter your activation code to get started',
        'စတင်အသုံးပြုရန် activation code ထည့်ပါ',
      );
  String get getStarted => _t('Get Started', 'စတင်အသုံးပြုမည်');
  String get noCode => _t("Don't have a code?", 'Code မရှိသေးဘူးလား?');
  String get linkKeyError => _t(
        'That is a link/key. Please enter the activation code from GC IT Solutions.',
        'ဒါက link/key ဖြစ်နေပါသည်။ GC IT Solutions မှ ပေးသော activation code ကိုသာ ထည့်ပါ။',
      );
  String get configError => _t(
        'Could not load your config. Please contact GC IT Solutions.',
        'Config ကို ဖွင့်၍ မရပါ။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
      );

  String activationError(String code) => switch (code) {
        'invalid_code' => _t(
            'Invalid code. Please check it and try again.',
            'Code မမှန်ပါ။ ပြန်စစ်ပြီး ထပ်ကြိုးစားပါ။',
          ),
        'expired' => _t(
            'Your subscription has expired. Please contact GC IT Solutions.',
            'သက်တမ်းကုန်သွားပါပြီ။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
          ),
        'revoked' => _t(
            'This code has been disabled. Please contact GC IT Solutions.',
            'ဤ code ကို ပိတ်ထားပါသည်။ GC IT Solutions ကို ဆက်သွယ်ပါ။',
          ),
        'device_limit' => _t(
            'Device limit reached.',
            'Device အရေအတွက် ပြည့်သွားပါပြီ။',
          ),
        'rate_limited' => _t(
            'Too many attempts. Please wait a few minutes and try again.',
            'အကြိမ်များသွားပါပြီ။ မိနစ်အနည်းငယ် စောင့်ပြီး ပြန်ကြိုးစားပါ။',
          ),
        _ => _t(
            'No internet connection. Please try again.',
            'Internet မရှိပါ။ ထပ်ကြိုးစားပါ။',
          ),
      };
}
