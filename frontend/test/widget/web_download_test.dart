import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:social_dx/core/api/api_endpoints.dart';
import 'package:social_dx/features/downloads/presentation/widgets/download_task_card.dart';
import 'package:social_dx/l10n/l10n.dart';
import 'package:social_dx/shared/models/download_models.dart';
import 'package:social_dx/shared/models/enums.dart';

void main() {
  test('ApiEndpoints.downloadFileUrl normalizes base URL and itemIndex', () {
    expect(
      ApiEndpoints.downloadFileUrl('http://127.0.0.1:8000/', 'abc-123'),
      'http://127.0.0.1:8000/api/v1/downloads/abc-123/file',
    );
    expect(
      ApiEndpoints.downloadFileUrl(
        'http://127.0.0.1:8000',
        'abc-123',
        itemIndex: 2,
      ),
      'http://127.0.0.1:8000/api/v1/downloads/abc-123/file?item_index=2',
    );
  });

  testWidgets(
    'DownloadTaskCard triggers browser file download on completed single files',
    (tester) async {
      String? launchedUrl;
      String? launchedFilename;

      final task = DownloadTask(
        id: 'web-1',
        url: 'https://www.youtube.com/watch?v=1',
        platform: SocialPlatform.youtube,
        title: 'Web Downloadable Clip',
        mode: DownloadMode.video,
        outputFormat: 'mp4',
        status: DownloadStatus.completed,
        progress: const DownloadProgress(
          percentage: 100,
          downloadedBytes: 1024,
          totalBytes: 1024,
        ),
        filename: 'Web Downloadable Clip.mp4',
        relativePath: 'youtube/Web Downloadable Clip.mp4',
        fileSize: 1024,
        fileCount: 1,
        createdAt: DateTime.utc(2026, 12, 31),
        updatedAt: DateTime.utc(2026, 12, 31),
      );

      await tester.pumpWidget(
        MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: Padding(
              padding: const EdgeInsets.all(16),
              child: DownloadTaskCard(
                task: task,
                isBusy: false,
                backendBaseUrl: 'http://127.0.0.1:8000/',
                forceWebSaveAction: true,
                webDownloadLauncher: ({required String url, String? filename}) {
                  launchedUrl = url;
                  launchedFilename = filename;
                  return true;
                },
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.byKey(const Key('save_file_btn_web-1')));
      await tester.pump();

      expect(
        launchedUrl,
        'http://127.0.0.1:8000/api/v1/downloads/web-1/file',
      );
      expect(launchedFilename, 'Web Downloadable Clip.mp4');
    },
  );
}
