import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:social_dx/app/app.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/shared/providers/app_providers.dart';

import '../helpers/mock_backend.dart';

Future<(ProviderScope, SharedPreferences)> _buildResponsiveTestApp({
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
    'Instagram carousel preserves item order and submits selected image_ids',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter();
      final (app, _) = await _buildResponsiveTestApp(adapter: adapter);
      await tester.pumpWidget(app);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      await tester.enterText(
        find.byKey(const Key('dashboard_url_input')),
        'https://www.instagram.com/p/C123carousel/',
      );
      await tester.tap(find.byKey(const Key('dashboard_analyze_button')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Instagram Travel Carousel'), findsOneWidget);
      expect(find.text('Gallery Items (2 of 2 selected)'), findsOneWidget);
      expect(find.text('Slide One'), findsOneWidget);
      expect(find.text('Slide Two'), findsOneWidget);

      // Deselect first item and verify only slide_1 is submitted.
      final firstSlide = find.byKey(const Key('gallery_item_slide_0'));
      await tester.ensureVisible(firstSlide);
      await tester.pump();
      await tester.tap(firstSlide);
      await tester.pump();
      expect(find.text('Gallery Items (1 of 2 selected)'), findsOneWidget);

      final downloadBtn = find.byKey(const Key('analysis_download_button'));
      await tester.ensureVisible(downloadBtn);
      await tester.pump();
      await tester.tap(downloadBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(adapter.recordedDownloadPayloads.single['mode'], 'gallery');
      expect(
        adapter.recordedDownloadPayloads.single['image_ids'],
        ['slide_1'],
      );
    },
  );

  testWidgets(
    'Settings screen persists theme switch and tests backend URL cleanly',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final adapter = MockSocialDxAdapter();
      final (app, prefs) = await _buildResponsiveTestApp(
        adapter: adapter,
        initialLocation: '/settings',
      );
      await tester.pumpWidget(app);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('Settings'), findsWidgets);
      expect(find.textContaining('Social DX'), findsNothing);
      expect(find.textContaining('FFmpeg'), findsNothing);
      expect(find.textContaining('SQLite'), findsNothing);

      await tester.tap(find.text('Light'));
      await tester.pump();
      expect(prefs.getString('socialdx.theme_mode'), 'light');

      final advTile = find.byKey(const Key('settings_advanced_connection_tile'));
      await tester.scrollUntilVisible(
        advTile,
        300,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.tap(advTile);
      await tester.pumpAndSettle();

      final urlInput = find.byKey(const Key('settings_backend_url_input'));
      await tester.ensureVisible(urlInput);
      await tester.enterText(urlInput, 'http://127.0.0.1:8000/');
      final testBtn = find.byKey(const Key('settings_test_connection_btn'));
      await tester.ensureVisible(testBtn);
      await tester.tap(testBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(prefs.getString('socialdx.backend_base_url'), 'http://127.0.0.1:8000');
      expect(find.textContaining('Connected to NexFetch.'), findsOneWidget);
    },
  );

  testWidgets(
    'Responsive shell adapts cleanly across mobile, tablet, and desktop widths',
    (tester) async {
      addTearDown(tester.view.reset);
      final adapter = MockSocialDxAdapter();

      // Mobile (< 600px): NavigationBar
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      final (mobileApp, _) = await _buildResponsiveTestApp(adapter: adapter);
      await tester.pumpWidget(mobileApp);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(find.byType(NavigationRail), findsNothing);

      // Tablet (800px): Compact NavigationRail
      tester.view.physicalSize = const Size(800, 900);
      await tester.pump();
      expect(find.byType(NavigationBar), findsNothing);
      final compactRail = tester.widget<NavigationRail>(find.byType(NavigationRail));
      expect(compactRail.extended, isFalse);

      // Desktop (1280px): Extended NavigationRail
      tester.view.physicalSize = const Size(1280, 900);
      await tester.pump();
      final wideRail = tester.widget<NavigationRail>(find.byType(NavigationRail));
      expect(wideRail.extended, isTrue);
    },
  );
}
