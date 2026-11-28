// ViraDesk auto-update.
// Checks a public latest.json and, when a newer build exists for this
// platform, asks the user and installs it:
//   Windows -> downloads the MSI, verifies sha256, runs msiexec (upgrade)
//   Android -> opens the APK download (Android then asks to install)
// Other platforms are not prompted.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:url_launcher/url_launcher.dart';

import 'common.dart';
import 'viradesk_build.dart';

const String kViraDeskLatestUrl =
    'https://github.com/roozmehr/viradesk-releases/releases/latest/download/latest.json';

bool _vdStarted = false;
bool _vdBusy = false;
int _vdDismissedBuild = 0;

bool get _vdFa => Platform.localeName.toLowerCase().startsWith('fa');
String _vdT(String fa, String en) => _vdFa ? fa : en;

void viradeskCheckUpdate() {
  if (_vdStarted || kViraDeskBuild <= 0) return;
  if (!(Platform.isWindows || Platform.isAndroid)) return;
  _vdStarted = true;
  Timer(const Duration(seconds: 20), () => _vdCheck());
  Timer.periodic(const Duration(hours: 6), (_) => _vdCheck());
}

Future<void> _vdCheck() async {
  if (_vdBusy) return;
  _vdBusy = true;
  try {
    final resp = await http
        .get(Uri.parse(kViraDeskLatestUrl))
        .timeout(const Duration(seconds: 30));
    if (resp.statusCode != 200) return;
    final info = jsonDecode(utf8.decode(resp.bodyBytes));
    if (info is! Map) return;
    final asset = info[Platform.isWindows ? 'windows_msi' : 'android_apk'];
    if (asset is! Map) return;
    final build = (asset['build'] as num?)?.toInt() ?? 0;
    final url = asset['url'];
    if (url is! String || build <= kViraDeskBuild || build == _vdDismissedBuild) {
      return;
    }
    final ctx = globalKey.currentContext;
    if (ctx == null) return;
    final version = '${info['version'] ?? ''} (build $build)';
    final notes = (info['notes'] ?? '').toString();
    final ok = await showDialog<bool>(
      context: ctx,
      barrierDismissible: false,
      builder: (c) => Directionality(
        textDirection: _vdFa ? TextDirection.rtl : TextDirection.ltr,
        child: AlertDialog(
          title: Text(_vdT('نسخهٔ جدید ViraDesk', 'New ViraDesk version')),
          content: Text(_vdT(
                  'نسخهٔ $version آماده است. الان نصب شود؟',
                  'Version $version is available. Install now?') +
              (notes.isEmpty ? '' : '\n\n$notes')),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(c).pop(false),
              child: Text(_vdT('بعداً', 'Later')),
            ),
            ElevatedButton(
              onPressed: () => Navigator.of(c).pop(true),
              child: Text(_vdT('نصب', 'Install')),
            ),
          ],
        ),
      ),
    );
    if (ok != true) {
      _vdDismissedBuild = build;
      return;
    }
    if (Platform.isWindows) {
      await _vdInstallWindows(asset);
    } else {
      await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
    }
  } catch (e) {
    debugPrint('ViraDesk update: $e');
  } finally {
    _vdBusy = false;
  }
}

Future<void> _vdInstallWindows(Map asset) async {
  final url = asset['url'].toString();
  final expected = (asset['sha256'] ?? '').toString().toLowerCase();
  final name = (asset['file_name'] ?? 'viradesk-update.msi').toString();
  showToast(_vdT('در حال دانلود نسخهٔ جدید...', 'Downloading the new version...'));
  final resp =
      await http.get(Uri.parse(url)).timeout(const Duration(minutes: 15));
  if (resp.statusCode != 200) {
    showToast(_vdT('دانلود ناموفق بود', 'Download failed'));
    return;
  }
  final digest = sha256.convert(resp.bodyBytes).toString();
  if (expected.isEmpty || digest != expected) {
    showToast(_vdT('فایل دانلودشده معتبر نیست', 'Downloaded file is not valid'));
    return;
  }
  final dir = await Directory.systemTemp.createTemp('viradesk-update');
  final file = File('${dir.path}${Platform.pathSeparator}$name');
  await file.writeAsBytes(resp.bodyBytes, flush: true);
  await Process.start(
    'msiexec',
    ['/i', file.path, '/passive', '/norestart'],
    mode: ProcessStartMode.detached,
  );
}
