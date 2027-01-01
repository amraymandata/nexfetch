import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:social_dx/app/app.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/shared/providers/app_providers.dart';
import 'package:social_dx/shared/widgets/brand_gradient_button.dart';

import 'helpers/mock_backend.dart';

Future<ProviderScope> _buildTestApp({
  required MockSocialDxAdapter adapter,
  String initialLocation = '/',
}) async {
  SharedPreferences.setMockInitialValues({});
  final prefs = await SharedPreferences.getInstance();
  final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
    ..httpClientAdapter = adapter;
  final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

  return ProviderScope(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(prefs),
      apiClientProvider.overrideWithValue(apiClient),
    ],
    child: SocialDxApp(initialLocation: initialLocation),
  );
}

void main() {
  testWidgets(
    'Home page is minimal, renames Dashboard to Home, detects platform, and analyzes video flow',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter(ffmpegAvailable: true);
      await tester.pumpWidget(await _buildTestApp(adapter: adapter));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('NexFetch'), findsWidgets);
      expect(find.text('Ultra-Fast Media Downloader'), findsOneWidget);
      expect(find.text('Backend Ready'), findsNothing);
      expect(find.textContaining('Social DX'), findsNothing);
      expect(find.textContaining('FFmpeg'), findsNothing);
      expect(find.textContaining('SQLite'), findsNothing);
      expect(find.text('Home'), findsOneWidget);
      expect(find.text('Downloads'), findsOneWidget);
      expect(find.text('Settings'), findsOneWidget);
      expect(find.text('Dashboard'), findsNothing);
      expect(find.text('Media Analysis'), findsNothing);
      expect(find.text('History'), findsNothing);

      // Removed clutter items must not appear on Home.
      expect(find.text('Active Queue'), findsNothing);
      expect(find.text('Recent Downloads'), findsNothing);
      expect(find.text('Supported Platforms'), findsNothing);
      expect(find.text('Manage Downloads'), findsNothing);
      expect(find.text('Download History'), findsNothing);
      expect(find.byKey(const Key('dashboard_locale_toggle')), findsNothing);
      expect(find.text('Phase 5'), findsNothing);

      // Pinterest and LinkedIn are listed in the Home subtitle.
      expect(find.textContaining('Pinterest'), findsOneWidget);
      expect(find.textContaining('LinkedIn'), findsOneWidget);

      // Empty submit triggers friendly validation message without calling /analyze.
      await tester.tap(find.byKey(const Key('dashboard_analyze_button')));
      await tester.pump();
      expect(
        find.text('Please paste a link first.'),
        findsOneWidget,
      );
      expect(adapter.recordedAnalyzePayloads, isEmpty);

      // Entering valid YouTube URL detects platform cleanly without status jargon.
      await tester.enterText(
        find.byKey(const Key('dashboard_url_input')),
        'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
      );
      await tester.pump();
      expect(find.text('YouTube'), findsOneWidget);
      expect(find.text('• Active'), findsNothing);

      await tester.tap(find.byKey(const Key('dashboard_analyze_button')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(adapter.recordedAnalyzePayloads.length, 1);
      expect(find.byKey(const Key('inline_media_analysis_panel')), findsOneWidget);
      expect(find.text('NexFetch Sample Video'), findsOneWidget);
      expect(find.text('1080p'), findsOneWidget);
      expect(find.text('720p'), findsOneWidget);
      expect(find.textContaining('Open last analyzed media'), findsNothing);
      expect(find.textContaining('• Merge'), findsNothing);
      expect(find.textContaining('FFmpeg'), findsNothing);

      // Switch to Audio Only and check bitrate cap & quality notice.
      final audioChip = find.byKey(const Key('mode_chip_audioOnly'));
      await tester.ensureVisible(audioChip);
      await tester.tap(audioChip);
      await tester.pump();
      expect(find.text('MP3'), findsOneWidget);
      expect(find.text('FLAC (Lossless)'), findsOneWidget);
      expect(
        find.textContaining('does not improve original source quality'),
        findsOneWidget,
      );

      // Switch back to Video + Audio and queue download.
      await tester.tap(find.byKey(const Key('mode_chip_videoWithAudio')));
      await tester.pump();

      final downloadBtn = find.byKey(const Key('analysis_download_button'));
      await tester.ensureVisible(downloadBtn);
      await tester.pump();
      await tester.tap(downloadBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(adapter.recordedDownloadPayloads.length, 1);
      expect(find.text('Mocked Social Media Download'), findsOneWidget);
      expect(find.text('42.5%'), findsOneWidget);

      // Cancel active download via confirmation dialog.
      await tester.tap(find.byKey(const Key('cancel_btn_task-1')));
      await tester.pump();
      expect(find.text('Cancel download?'), findsOneWidget);
      await tester.tap(find.text('Cancel Download'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Cancelled'), findsWidgets);
      expect(find.byKey(const Key('retry_btn_task-1')), findsOneWidget);

      // Filter unified Downloads tabs: Completed hides cancelled task; Failed shows it.
      await tester.tap(find.byKey(const Key('downloads_filter_completed')));
      await tester.pump();
      expect(find.text('No matching downloads'), findsOneWidget);

      await tester.tap(find.byKey(const Key('downloads_filter_failed')));
      await tester.pump();
      expect(find.text('Mocked Social Media Download'), findsOneWidget);
    },
  );

  testWidgets(
    'FFmpeg unavailable disables merge-only 1080p and defaults to 720p progressive',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter(ffmpegAvailable: false);
      await tester.pumpWidget(await _buildTestApp(adapter: adapter));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Connected (No FFmpeg)'), findsNothing);
      expect(find.textContaining('FFmpeg'), findsNothing);

      await tester.enterText(
        find.byKey(const Key('dashboard_url_input')),
        'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
      );
      await tester.tap(find.byKey(const Key('dashboard_analyze_button')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('1080p (Unavailable)'), findsOneWidget);

      // Selecting unavailable 1080p shows a plain-language message and disables download.
      final chip1080 = find.byKey(const Key('res_chip_1080'));
      await tester.ensureVisible(chip1080);
      await tester.pump();
      await tester.tap(chip1080);
      await tester.pump();
      expect(
        find.text('Selected quality (1080p) is currently unavailable on this device.'),
        findsOneWidget,
      );
      final btn = tester.widget<BrandGradientButton>(
        find.byKey(const Key('analysis_download_button')),
      );
      expect(btn.onPressed, isNull);
    },
  );

  testWidgets(
    'Backend offline shows graceful notice and retry recovers when server returns',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter(backendOffline: true);
      await tester.pumpWidget(await _buildTestApp(adapter: adapter));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Downloader service is offline'), findsOneWidget);

      adapter.backendOffline = false;
      await tester.tap(find.text('Retry').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Downloader service is offline'), findsNothing);
      expect(find.text('Backend Ready'), findsNothing);
    },
  );

  testWidgets(
    'Download Manager polls active tasks, stops when completed, and supports retry',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final now = DateTime.now().toUtc().toIso8601String();
      final adapter = MockSocialDxAdapter()
        ..seedTasks([
          {
            'id': 'poll-1',
            'url': 'https://www.youtube.com/watch?v=poll',
            'platform': 'youtube',
            'title': 'Polling Tracked Video',
            'mode': 'video',
            'output_format': 'mp4',
            'status': 'downloading',
            'progress': {
              'percentage': 25.0,
              'downloaded_bytes': 250000,
              'total_bytes': 1000000,
              'speed_bytes_per_sec': 250000.0,
              'eta_seconds': 3,
            },
            'file_count': 1,
            'failed_count': 0,
            'items': <Map<String, dynamic>>[],
            'warnings': <String>[],
            'created_at': now,
            'updated_at': now,
          },
          {
            'id': 'fail-1',
            'url': 'https://x.com/u/status/1',
            'platform': 'x',
            'title': 'Failed Post Retry Target',
            'mode': 'video',
            'output_format': 'mp4',
            'status': 'failed',
            'progress': {'percentage': 0.0, 'downloaded_bytes': 0},
            'file_count': 1,
            'failed_count': 0,
            'items': <Map<String, dynamic>>[],
            'warnings': <String>[],
            'error_code': 'NETWORK_ERROR',
            'error_message': 'Temporary timeout',
            'created_at': now,
            'updated_at': now,
          },
        ]);

      await tester.pumpWidget(
        await _buildTestApp(adapter: adapter, initialLocation: '/downloads'),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Polling Tracked Video'), findsOneWidget);
      expect(find.text('25.0%'), findsOneWidget);
      expect(find.text('Failed Post Retry Target'), findsOneWidget);

      // Simulate backend completing the active download on next poll tick.
      adapter.tasks.first['status'] = 'completed';
      adapter.tasks.first['progress'] = {
        'percentage': 100.0,
        'downloaded_bytes': 1000000,
        'total_bytes': 1000000,
      };
      adapter.tasks.first['filename'] = 'Polling Tracked Video.mp4';
      adapter.tasks.first['file_size'] = 1000000;
      adapter.tasks.first['relative_path'] = 'youtube/video/Polling Tracked Video.mp4';

      await tester.pump(const Duration(milliseconds: 1600));
      await tester.pump(const Duration(milliseconds: 100));

      // Active count is now 0 and completed task displays terminal details.
      expect(find.text('25.0%'), findsNothing);
      expect(find.textContaining('File: Polling Tracked Video.mp4'), findsOneWidget);

      // Trigger retry on failed task and confirm it transitions back to Queued.
      await tester.tap(find.byKey(const Key('retry_btn_fail-1')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Queued'), findsWidgets);
    },
  );
}
