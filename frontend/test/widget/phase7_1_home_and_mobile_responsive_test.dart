import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:social_dx/app/app.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/core/desktop/backend_sidecar.dart';
import 'package:social_dx/shared/models/analysis_models.dart';
import 'package:social_dx/shared/providers/app_providers.dart';

import '../helpers/mock_backend.dart';

class _HeaderCaptureAdapter implements HttpClientAdapter {
  Map<String, dynamic>? lastHeaders;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastHeaders = Map<String, dynamic>.from(options.headers);
    return ResponseBody.fromString(
      jsonEncode({
        'status': 'ok',
        'app': 'NexFetch',
        'version': '1.0.0',
        'environment': 'test',
        'history_persistence': 'sqlite',
      }),
      200,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );
  }
}

void main() {
  test('ApiClient.setAuthToken attaches and clears X-Social-DX-Token header', () async {
    final adapter = _HeaderCaptureAdapter();
    final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
      ..httpClientAdapter = adapter;
    final client = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

    await client.get<Map<String, dynamic>>('/api/v1/health');
    expect(adapter.lastHeaders?.containsKey('X-Social-DX-Token'), isFalse);

    client.setAuthToken('desktop-token-12345');
    await client.get<Map<String, dynamic>>('/api/v1/health');
    expect(adapter.lastHeaders?['X-Social-DX-Token'], 'desktop-token-12345');

    client.setAuthToken(null);
    await client.get<Map<String, dynamic>>('/api/v1/health');
    expect(adapter.lastHeaders?.containsKey('X-Social-DX-Token'), isFalse);
  });

  test('BackendSidecarManager adopts an existing healthy backend without spawning', () async {
    final dio = Dio()..httpClientAdapter = _HeaderCaptureAdapter();
    final manager = BackendSidecarManager(probeDio: dio);

    final status = await manager.ensureRunning(
      configuredBaseUrl: 'http://127.0.0.1:8000',
    );
    if (Platform.isWindows || Platform.isLinux || Platform.isMacOS) {
      expect(status.phase, SidecarPhase.externalBackend);
      expect(status.baseUrl, 'http://127.0.0.1:8000');
      expect(status.pid, isNull);
    } else {
      expect(status.phase, SidecarPhase.unmanaged);
    }
    await manager.stop();
  });

  testWidgets(
    'Instagram RESTRICTED_CONTENT links to Settings auth, saves token, and retries inline',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter(ffmpegAvailable: true);
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();
      final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
        ..transformer = SyncTransformer()
        ..httpClientAdapter = adapter;
      final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sharedPreferencesProvider.overrideWithValue(prefs),
            apiClientProvider.overrideWithValue(apiClient),
          ],
          child: const SocialDxApp(),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      const url = 'https://www.instagram.com/p/restricted/?utm_source=ig_web_copy_link';
      await tester.enterText(find.byKey(const Key('dashboard_url_input')), url);
      await tester.tap(find.byKey(const Key('dashboard_analyze_button')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 150));

      final authBtn = find.byKey(const Key('configure_instagram_auth_button'));
      expect(authBtn, findsOneWidget);
      await tester.tap(authBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));

      expect(find.text('Save Account Login for Private Posts'), findsOneWidget);
      final tokenSeg = find.text('Session Key');
      await tester.ensureVisible(tokenSeg);
      await tester.pumpAndSettle();
      await tester.tap(tokenSeg);
      await tester.pump();
      final tokenField = find.byKey(const Key('settings_ig_session_id_input'));
      await tester.ensureVisible(tokenField);
      await tester.enterText(
        tokenField,
        'test-ig-session-token-123',
      );
      final saveBtn = find.byKey(const Key('save_instagram_auth_btn'));
      await tester.ensureVisible(saveBtn);
      await tester.tap(saveBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      // Navigate back to Home and retry Analyze inline.
      await tester.tap(find.text('Home').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 150));

      await tester.tap(find.byKey(const Key('dashboard_analyze_button')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      expect(find.byKey(const Key('inline_media_analysis_panel')), findsOneWidget);
      expect(find.text('Instagram Travel Carousel'), findsOneWidget);

      // Verify Pinterest and LinkedIn platform badges render cleanly on Home input detection.
      await tester.tap(find.text('Home').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 150));

      await tester.enterText(
        find.byKey(const Key('dashboard_url_input')),
        'https://pin.it/abc123',
      );
      await tester.pump();
      expect(find.text('Pinterest'), findsOneWidget);

      await tester.enterText(
        find.byKey(const Key('dashboard_url_input')),
        'https://www.linkedin.com/posts/demo-12345-abcd',
      );
      await tester.pump();
      expect(find.text('LinkedIn'), findsOneWidget);
    },
  );

  testWidgets(
    'All screens render without overflow across mobile, tablet, and desktop in EN and AR RTL',
    (tester) async {
      addTearDown(tester.view.reset);
      final now = DateTime.now().toUtc().toIso8601String();
      final sizes = const [
        Size(360, 800),
        Size(390, 844),
        Size(800, 1024),
        Size(1280, 800),
      ];
      final routes = const ['/', '/downloads', '/settings'];

      for (final locale in const ['en', 'ar']) {
        for (final size in sizes) {
          tester.view.physicalSize = size;
          tester.view.devicePixelRatio = 1.0;

          final adapter = MockSocialDxAdapter(ffmpegAvailable: true)
            ..seedTasks([
              {
                'id': 'act-1',
                'url': 'https://www.youtube.com/watch?v=active',
                'platform': 'youtube',
                'title': 'Active Download With A Fairly Long Title For Narrow Mobile Wrapping',
                'mode': 'video',
                'output_format': 'mp4',
                'status': 'downloading',
                'progress': {
                  'percentage': 72.5,
                  'downloaded_bytes': 7250000,
                  'total_bytes': 10000000,
                  'speed_bytes_per_sec': 1500000.0,
                  'eta_seconds': 2,
                },
                'file_count': 1,
                'failed_count': 0,
                'items': <Map<String, dynamic>>[],
                'warnings': <String>[],
                'created_at': now,
                'updated_at': now,
              },
              {
                'id': 'done-1',
                'url': 'https://www.instagram.com/p/carousel/',
                'platform': 'instagram',
                'title': 'Completed Gallery Item',
                'mode': 'gallery',
                'output_format': 'jpg',
                'status': 'completed',
                'progress': {
                  'percentage': 100.0,
                  'downloaded_bytes': 2000000,
                  'total_bytes': 2000000,
                },
                'file_size': 2000000,
                'file_count': 2,
                'failed_count': 0,
                'relative_path': 'instagram/gallery/item',
                'items': <Map<String, dynamic>>[],
                'warnings': <String>[],
                'created_at': now,
                'updated_at': now,
                'completed_at': now,
              },
              {
                'id': 'fail-1',
                'url': 'https://x.com/user/status/999',
                'platform': 'x',
                'title': 'Failed Post Entry',
                'mode': 'video',
                'output_format': 'mp4',
                'status': 'failed',
                'progress': {'percentage': 0.0, 'downloaded_bytes': 0},
                'file_count': 1,
                'failed_count': 0,
                'items': <Map<String, dynamic>>[],
                'warnings': <String>[],
                'error_code': 'NETWORK_ERROR',
                'error_message': 'Request timed out',
                'created_at': now,
                'updated_at': now,
              },
            ]);

          for (final route in routes) {
            SharedPreferences.setMockInitialValues({
              'socialdx.locale_code': locale,
            });
            final prefs = await SharedPreferences.getInstance();
            final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
              ..transformer = SyncTransformer()
              ..httpClientAdapter = adapter;
            final apiClient =
                ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

            await tester.pumpWidget(
              ProviderScope(
                overrides: [
                  sharedPreferencesProvider.overrideWithValue(prefs),
                  apiClientProvider.overrideWithValue(apiClient),
                ],
                child: SocialDxApp(initialLocation: route),
              ),
            );
            await tester.pump();
            await tester.pump(const Duration(milliseconds: 100));

            if (route == '/') {
              // Verify inline analysis panel renders cleanly without overflow on Home.
              final container = ProviderScope.containerOf(
                tester.element(find.byType(SocialDxApp)),
              );
              container.read(analysisSessionProvider.notifier).setResult(
                    AnalysisResult.fromJson(
                      MockSocialDxAdapter.carouselAnalysisFixture(
                        'https://www.instagram.com/p/C123carousel/',
                      ),
                    ),
                  );
              await tester.pump();
              await tester.pump(const Duration(milliseconds: 250));
            }

            final err = tester.takeException();
            expect(
              err,
              isNull,
              reason: 'Overflow/exception on locale=$locale size=$size route=$route: $err',
            );

            if (size.width < 600) {
              expect(find.byType(NavigationBar), findsOneWidget);
            } else {
              expect(find.byType(NavigationRail), findsOneWidget);
            }
          }
        }
      }
    },
  );
}
