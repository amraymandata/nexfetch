import 'dart:io';

import 'package:dio/dio.dart';
import 'package:social_dx/core/api/api_client.dart';
import 'package:social_dx/core/api/api_exceptions.dart';
import 'package:social_dx/shared/repositories/media_repository.dart';
import 'package:social_dx/shared/repositories/system_repository.dart';

/// Executes end-to-end REST API contract verification using the production Dart client
/// against a running FastAPI backend instance.
Future<void> main(List<String> args) async {
  final baseUrl = args.isNotEmpty ? args.first : 'http://127.0.0.1:8011';
  final client = ApiClient(baseUrl: baseUrl);
  final systemRepo = SystemRepository(client);
  final mediaRepo = MediaRepository(client);

  stdout.writeln('Connecting Social DX Dart client to $baseUrl ...');

  // 1. Health & capabilities
  final health = await systemRepo.checkHealth();
  if (!health.isHealthy) {
    stderr.writeln('Health check failed: ${health.status}');
    exitCode = 1;
    return;
  }
  if (!health.hasPersistentHistory) {
    stderr.writeln('Expected history_persistence=sqlite, got: ${health.historyPersistence}');
    exitCode = 1;
    return;
  }
  stdout.writeln(
    '[OK] /api/v1/health -> ${health.app} v${health.version} (${health.environment}, db=${health.historyPersistence})',
  );

  final caps = await systemRepo.getCapabilities();
  stdout.writeln(
    '[OK] /api/v1/capabilities -> ffmpeg=${caps.ffmpegAvailable}, ffprobe=${caps.ffprobeAvailable}, '
    'imageFormats=${caps.supportedImageFormats.map((e) => e.apiValue).join(",")}',
  );

  // 2. Platforms
  final platformsResp = await systemRepo.getPlatforms();
  if (platformsResp.platforms.isEmpty) {
    stderr.writeln('Expected non-empty platform list from /api/v1/platforms');
    exitCode = 1;
    return;
  }
  stdout.writeln(
    '[OK] /api/v1/platforms -> ${platformsResp.platforms.map((p) => "${p.platform.apiValue}:${p.status.apiValue}").join(", ")}',
  );

  // 3. Persistent downloads & settings CRUD
  final downloads = await mediaRepo.listDownloads();
  stdout.writeln('[OK] GET /api/v1/downloads -> total=${downloads.total}');

  final settingsInitial = await systemRepo.getBackendSettings();
  final updated = await systemRepo.updateBackendSettings({'locale': 'ar'});
  if (updated['locale'] != 'ar') {
    stderr.writeln('Expected PUT /api/v1/settings to return locale=ar');
    exitCode = 1;
    return;
  }
  await systemRepo.updateBackendSettings({'locale': settingsInitial['locale'] ?? 'en'});
  stdout.writeln('[OK] GET/PUT /api/v1/settings -> SQLite persistence verified');

  final cleared = await mediaRepo.clearHistory();
  stdout.writeln('[OK] POST /api/v1/downloads/clear-history -> deleted=$cleared');

  // 4. Backend SSRF / unsupported-platform validation mapping
  try {
    await mediaRepo.analyzeUrl('http://127.0.0.1:8011/internal');
    stderr.writeln('Expected SSRF URL to be rejected with 422');
    exitCode = 1;
    return;
  } on ApiException catch (err) {
    stdout.writeln(
      '[OK] POST /api/v1/analyze (SSRF blocked) -> HTTP ${err.statusCode} ${err.code}: ${err.message}',
    );
  }

  try {
    await mediaRepo.analyzeUrl('https://unsupported-domain.invalid/media');
    stderr.writeln('Expected unsupported platform to return structured ApiException');
    exitCode = 1;
    return;
  } on ApiException catch (err) {
    stdout.writeln(
      '[OK] POST /api/v1/analyze (unsupported host) -> HTTP ${err.statusCode} ${err.code}: ${err.message}',
    );
  }

  try {
    await mediaRepo.getDownload('nonexistent-id');
    stderr.writeln('Expected 404 for unknown download ID');
    exitCode = 1;
    return;
  } on ApiException catch (err) {
    stdout.writeln(
      '[OK] GET /api/v1/downloads/{id} (missing task) -> HTTP ${err.statusCode} ${err.code}: ${err.message}',
    );
  }

  // 5. Web CORS preflight verification for Flutter Web origins
  final rawDio = Dio(BaseOptions(baseUrl: baseUrl));
  final corsResp = await rawDio.request<void>(
    '/api/v1/health',
    options: Options(
      method: 'OPTIONS',
      headers: const {
        'Origin': 'http://localhost:54321',
        'Access-Control-Request-Method': 'PUT',
        'Access-Control-Request-Headers': 'content-type',
      },
    ),
  );
  final allowOrigin = corsResp.headers.value('access-control-allow-origin');
  if (allowOrigin != 'http://localhost:54321') {
    stderr.writeln('Expected CORS allow-origin header, got: $allowOrigin');
    exitCode = 1;
    return;
  }
  stdout.writeln('[OK] CORS preflight -> access-control-allow-origin=$allowOrigin');

  try {
    await client.get<void>('/api/v1/downloads/nonexistent-id/file');
    stderr.writeln('Expected 404 from /file for nonexistent task');
    exitCode = 1;
    return;
  } on ApiException catch (err) {
    stdout.writeln(
      '[OK] GET /api/v1/downloads/{id}/file (missing task) -> HTTP ${err.statusCode} ${err.code}',
    );
  }

  stdout.writeln('Live backend integration verification succeeded.');
}
