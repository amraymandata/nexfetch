import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/shared/models/download_models.dart';
import 'package:social_dx/shared/models/enums.dart';
import 'package:social_dx/shared/providers/app_providers.dart';

import '../helpers/mock_backend.dart';

void main() {
  test('SettingsNotifier persists theme, URL, and format preferences', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final adapter = MockSocialDxAdapter();
    final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
      ..httpClientAdapter = adapter;
    final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

    final container = ProviderContainer(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(prefs),
        apiClientProvider.overrideWithValue(apiClient),
      ],
    );
    addTearDown(container.dispose);

    final notifier = container.read(settingsProvider.notifier);
    await notifier.setThemeMode(ThemeMode.light);
    await notifier.setLocaleCode('ar');
    await notifier.setMaxConcurrentDownloads(5);
    await notifier.setOrganizeByMediaType(true);
    await notifier.setBackendBaseUrl('http://10.0.2.2:8000/');
    await notifier.setDefaultVideoQuality(720);
    await notifier.setDefaultAudioFormat(AudioOutputFormat.flac);
    await notifier.setDefaultImageFormat(ImageOutputFormat.webp);

    expect(adapter.recordedSettingsUpdates, isNotEmpty);

    // Verify new container reads persisted state from SharedPreferences.
    final container2 = ProviderContainer(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(prefs),
      ],
    );
    addTearDown(container2.dispose);

    final reloaded = container2.read(settingsProvider);
    expect(reloaded.themeMode, ThemeMode.light);
    expect(reloaded.localeCode, 'ar');
    expect(reloaded.maxConcurrentDownloads, 5);
    expect(reloaded.organizeByMediaType, isTrue);
    expect(reloaded.backendBaseUrl, 'http://10.0.2.2:8000');
    expect(reloaded.defaultVideoQuality, 720);
    expect(reloaded.defaultAudioFormat, AudioOutputFormat.flac);
    expect(reloaded.defaultImageFormat, ImageOutputFormat.webp);
  });

  test('AnalysisSessionNotifier validates locally and handles API errors', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final adapter = MockSocialDxAdapter();
    final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
      ..httpClientAdapter = adapter;
    final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

    final container = ProviderContainer(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(prefs),
        apiClientProvider.overrideWithValue(apiClient),
      ],
    );
    addTearDown(container.dispose);

    final analyzer = container.read(analysisSessionProvider.notifier);
    final invalidOk = await analyzer.analyzeUrl('http://127.0.0.1/bad');
    expect(invalidOk, isFalse);
    expect(adapter.recordedAnalyzePayloads, isEmpty);
    expect(container.read(analysisSessionProvider).error?.code, 'INVALID_URL');

    final validOk = await analyzer.analyzeUrl(
      'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
    );
    expect(validOk, isTrue);
    expect(container.read(analysisSessionProvider).result, isNotNull);
  });

  test('DownloadsNotifier handles enqueue, cancel, retry, delete cleanly', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final adapter = MockSocialDxAdapter();
    final dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
      ..httpClientAdapter = adapter;
    final apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);

    final container = ProviderContainer(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(prefs),
        apiClientProvider.overrideWithValue(apiClient),
      ],
    );
    addTearDown(container.dispose);

    final notifier = container.read(downloadsProvider.notifier);
    await notifier.loadDownloads();

    final created = await notifier.enqueueDownload(
      const DownloadRequest(
        url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
        mode: DownloadMode.video,
        resolutionHeight: 720,
      ),
    );
    expect(container.read(downloadsProvider).activeCount, 1);

    await notifier.cancelDownload(created.id);
    expect(container.read(downloadsProvider).activeCount, 0);
    expect(container.read(downloadsProvider).cancelledCount, 1);

    await notifier.retryDownload(created.id);
    expect(container.read(downloadsProvider).activeCount, 1);

    await notifier.cancelDownload(created.id);
    await notifier.deleteDownload(created.id);
    expect(container.read(downloadsProvider).tasks, isEmpty);
  });
}
