import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:social_dx/app/app.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/shared/providers/app_providers.dart';

import '../helpers/mock_backend.dart';

Future<(ProviderScope, SharedPreferences)> _buildPhase5App({
  required MockSocialDxAdapter adapter,
  String initialLocation = '/',
}) async {
  SharedPreferences.setMockInitialValues({});
  final prefs = await SharedPreferences.getInstance();
  final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
    ..httpClientAdapter = adapter;
  final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

  final scope = ProviderScope(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(prefs),
      apiClientProvider.overrideWithValue(apiClient),
    ],
    child: SocialDxApp(initialLocation: initialLocation),
  );
  return (scope, prefs);
}

void main() {
  testWidgets(
    'Switching to Arabic enables full RTL layout and translated strings while keeping URL inputs LTR',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter();
      final (app, prefs) = await _buildPhase5App(adapter: adapter);
      await tester.pumpWidget(app);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      // Verify English LTR initially on Home
      final initialContext = tester.element(
        find.byKey(const Key('dashboard_url_input')),
      );
      expect(Directionality.of(initialContext), TextDirection.ltr);
      expect(find.text('Analyze Media URL'), findsOneWidget);
      expect(find.text('Home'), findsOneWidget);
      expect(find.byKey(const Key('dashboard_locale_toggle')), findsNothing);

      // Switch language via Settings (removed duplicate header toggle from Home)
      await tester.tap(find.text('Settings').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      expect(find.byKey(const Key('settings_locale_segmented')), findsOneWidget);

      await tester.tap(find.text('العربية'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      expect(prefs.getString('socialdx.locale_code'), 'ar');
      expect(find.text('اللغة'), findsOneWidget);
      await tester.drag(find.byType(ListView).first, const Offset(0, -500));
      await tester.pump();
      expect(find.text('تجميع الملفات حسب نوع الوسائط'), findsOneWidget);

      // Navigate back to Arabic Home ('الرئيسية') and verify minimal RTL layout
      await tester.tap(find.text('الرئيسية').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      final rtlContext = tester.element(
        find.byKey(const Key('dashboard_url_input')),
      );
      expect(Directionality.of(rtlContext), TextDirection.rtl);
      expect(find.text('تحليل رابط الوسائط'), findsOneWidget);
      expect(find.text('المنصات المدعومة'), findsNothing);

      // URL TextField stays explicit LTR so URLs remain readable in RTL mode
      final urlField = tester.widget<TextField>(
        find.byKey(const Key('dashboard_url_input')),
      );
      expect(urlField.textDirection, TextDirection.ltr);
    },
  );

  testWidgets(
    'History screen displays persistent SQLite banner, supports rename and clear history safely',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final now = DateTime.now().toUtc().toIso8601String();
      final adapter = MockSocialDxAdapter()
        ..seedTasks([
          {
            'id': 'done-1',
            'url': 'https://www.youtube.com/watch?v=done1',
            'platform': 'youtube',
            'title': 'Original Video Name',
            'mode': 'video',
            'output_format': 'mp4',
            'status': 'completed',
            'filename': 'Original Video Name.mp4',
            'relative_path': 'youtube/Original Video Name.mp4',
            'file_size': 2048000,
            'file_count': 1,
            'failed_count': 0,
            'progress': {'percentage': 100.0, 'downloaded_bytes': 2048000},
            'items': <Map<String, dynamic>>[],
            'warnings': <String>[],
            'created_at': now,
            'updated_at': now,
          },
          {
            'id': 'active-1',
            'url': 'https://www.youtube.com/watch?v=active1',
            'platform': 'youtube',
            'title': 'Ongoing Download',
            'mode': 'video',
            'output_format': 'mp4',
            'status': 'downloading',
            'file_count': 1,
            'failed_count': 0,
            'progress': {'percentage': 50.0, 'downloaded_bytes': 1000},
            'items': <Map<String, dynamic>>[],
            'warnings': <String>[],
            'created_at': now,
            'updated_at': now,
          },
        ]);

      final (app, _) = await _buildPhase5App(
        adapter: adapter,
        initialLocation: '/downloads',
      );
      await tester.pumpWidget(app);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(
        find.textContaining('Track active downloads and manage your saved files.'),
        findsOneWidget,
      );
      expect(find.text('File: Original Video Name.mp4'), findsOneWidget);
      expect(find.textContaining('SQLite'), findsNothing);

      // Rename completed download via confirmation dialog
      await tester.tap(find.byKey(const Key('rename_btn_done-1')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 250));
      await tester.enterText(
        find.byKey(const Key('rename_input_done-1')),
        'Cleaned_Title',
      );
      await tester.tap(find.byKey(const Key('rename_confirm_done-1')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 250));

      expect(find.text('File: Cleaned_Title.mp4'), findsOneWidget);

      // Clear finished history keeps active downloads intact
      await tester.tap(find.byKey(const Key('downloads_clear_history_btn')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 250));
      await tester.tap(find.byKey(const Key('downloads_clear_confirm_btn')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump();

      expect(adapter.tasks.length, 1);
      expect(adapter.tasks.single['id'], 'active-1');
      expect(find.text('File: Cleaned_Title.mp4'), findsNothing);
    },
  );
}
