import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/core/api/api_exceptions.dart';
import 'package:social_dx/shared/models/download_models.dart';
import 'package:social_dx/shared/models/enums.dart';
import 'package:social_dx/shared/repositories/media_repository.dart';
import 'package:social_dx/shared/repositories/system_repository.dart';

import '../helpers/mock_backend.dart';

void main() {
  late MockSocialDxAdapter adapter;
  late Dio dio;
  late ApiClient apiClient;
  late SystemRepository systemRepo;
  late MediaRepository mediaRepo;

  setUp(() {
    adapter = MockSocialDxAdapter(ffmpegAvailable: true);
    dio = Dio(BaseOptions(baseUrl: 'http://127.0.0.1:8000'))
      ..httpClientAdapter = adapter;
    apiClient = ApiClient(baseUrl: 'http://127.0.0.1:8000', dio: dio);
    systemRepo = SystemRepository(apiClient);
    mediaRepo = MediaRepository(apiClient);
  });

  test('SystemRepository retrieves health, capabilities, and platforms', () async {
    final health = await systemRepo.checkHealth();
    final caps = await systemRepo.getCapabilities();
    final platforms = await systemRepo.getPlatforms();

    expect(health.isHealthy, isTrue);
    expect(caps.ffmpegAvailable, isTrue);
    expect(platforms.platforms.length, 5);
    expect(
      platforms.platforms
          .firstWhere((p) => p.platform == SocialPlatform.snapchat)
          .status,
      PlatformSupportStatus.partial,
    );
    expect(
      platforms.platforms.any((p) => p.platform == SocialPlatform.pinterest),
      isTrue,
    );
    expect(
      platforms.platforms.any((p) => p.platform == SocialPlatform.linkedin),
      isTrue,
    );
  });

  test('MediaRepository analyzes URL and performs download CRUD', () async {
    final analysis = await mediaRepo.analyzeUrl(
      'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
    );
    expect(analysis.metadata.platform, SocialPlatform.youtube);
    expect(analysis.availableResolutions.first.height, 1080);

    final created = await mediaRepo.enqueueDownload(
      const DownloadRequest(
        url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
        mode: DownloadMode.video,
        resolutionHeight: 1080,
        videoContainer: VideoContainer.mp4,
      ),
    );
    expect(created.status, DownloadStatus.downloading);

    final listed = await mediaRepo.listDownloads();
    expect(listed.total, 1);

    final cancelled = await mediaRepo.cancelDownload(created.id);
    expect(cancelled.status, DownloadStatus.cancelled);

    final retried = await mediaRepo.retryDownload(created.id);
    expect(retried.status, DownloadStatus.queued);

    await mediaRepo.deleteDownload(created.id);
    final afterDelete = await mediaRepo.listDownloads();
    expect(afterDelete.total, 0);
  });

  test('MediaRepository maps API errors into ApiException', () async {
    await expectLater(
      () => mediaRepo.analyzeUrl('https://instagram.com/p/private-post/'),
      throwsA(
        isA<ApiException>().having(
          (e) => e.code,
          'code',
          'RESTRICTED_CONTENT',
        ),
      ),
    );

    adapter.backendOffline = true;
    await expectLater(
      () => systemRepo.checkHealth(),
      throwsA(
        isA<ApiException>().having(
          (e) => e.isConnectionError,
          'isConnectionError',
          isTrue,
        ),
      ),
    );
  });

  test('ApiClient updateBaseUrl propagates cleanly', () {
    apiClient.updateBaseUrl('http://10.0.2.2:8000');
    expect(apiClient.baseUrl, 'http://10.0.2.2:8000');
  });
}
