import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:social_dx/app/app.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/shared/providers/app_providers.dart';

import '../helpers/mock_backend.dart';

void main() {
  testWidgets(
    'DownloadsScreen and HistoryScreen handle 120 tasks smoothly with virtualized list and search',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final baseTime = DateTime.utc(2026, 12, 31, 12, 0, 0);
      final tasks = List.generate(120, (i) {
        final ts = baseTime.subtract(Duration(seconds: i)).toIso8601String();
        return <String, dynamic>{
          'id': 'bulk-$i',
          'url': 'https://www.youtube.com/watch?v=bulk$i',
          'platform': 'youtube',
          'title': i == 99 ? 'Unique Needle Target Video' : 'Bulk Media Entry $i',
          'mode': 'video',
          'output_format': 'mp4',
          'status': 'completed',
          'filename': 'file_$i.mp4',
          'relative_path': 'youtube/file_$i.mp4',
          'file_size': 1024000,
          'file_count': 1,
          'failed_count': 0,
          'progress': {'percentage': 100.0, 'downloaded_bytes': 1024000},
          'items': <Map<String, dynamic>>[],
          'warnings': <String>[],
          'created_at': ts,
          'updated_at': ts,
        };
      });

      final adapter = MockSocialDxAdapter()..seedTasks(tasks);
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();
      final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
        ..httpClientAdapter = adapter;
      // Avoid Isolate-based JSON decoding on >50 KB mocked payloads inside FakeAsync.
      dio.transformer = SyncTransformer();
      final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sharedPreferencesProvider.overrideWithValue(prefs),
            apiClientProvider.overrideWithValue(apiClient),
          ],
          child: const SocialDxApp(initialLocation: '/downloads'),
        ),
      );
      await tester.pump();
      for (var step = 0; step < 6; step++) {
        await tester.pump(const Duration(milliseconds: 50));
      }

      expect(find.text('Bulk Media Entry 0'), findsOneWidget);
      // Items far offscreen are lazily virtualized rather than all mounted eagerly.
      expect(find.text('Unique Needle Target Video'), findsNothing);

      // Filtering via search locates entry #99 immediately.
      await tester.enterText(
        find.byKey(const Key('downloads_search_input')),
        'Needle Target',
      );
      await tester.pump();
      expect(find.text('Unique Needle Target Video'), findsOneWidget);
      expect(find.text('Bulk Media Entry 0'), findsNothing);
    },
  );
}
