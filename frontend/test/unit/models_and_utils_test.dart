import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:social_dx/core/api/api_exceptions.dart';
import 'package:social_dx/core/utils/formatters.dart';
import 'package:social_dx/core/utils/url_utils.dart';
import 'package:social_dx/shared/models/analysis_models.dart';
import 'package:social_dx/shared/models/download_models.dart';
import 'package:social_dx/shared/models/enums.dart';
import 'package:social_dx/shared/models/system_models.dart';

void main() {
  group('UrlUtils', () {
    test('validates public media URLs and blocks unsafe inputs', () {
      expect(UrlUtils.validateMediaUrl(''), isNotNull);
      expect(UrlUtils.validateMediaUrl('   '), isNotNull);
      expect(UrlUtils.validateMediaUrl('https://bad url.com'), isNotNull);
      expect(UrlUtils.validateMediaUrl('ftp://youtube.com/watch?v=1'), isNotNull);
      expect(UrlUtils.validateMediaUrl('https://user:pass@youtube.com/v'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://localhost:8000/test'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://127.0.0.1:8000/test'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://10.0.0.5/media.mp4'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://192.168.1.1/video'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://172.16.0.1/video'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://[::1]:8000/video'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://service.local/test'), isNotNull);
      expect(UrlUtils.validateMediaUrl('http://intranet/media'), isNotNull);

      expect(
        UrlUtils.validateMediaUrl('https://www.youtube.com/watch?v=dQw4w9WgXcQ'),
        isNull,
      );
      expect(
        UrlUtils.validateMediaUrl('https://vm.tiktok.com/ZM8example/'),
        isNull,
      );
    });

    test('detects platforms safely without host spoofing', () {
      expect(
        UrlUtils.detectPlatform('https://youtu.be/dQw4w9WgXcQ'),
        SocialPlatform.youtube,
      );
      expect(
        UrlUtils.detectPlatform('https://fb.watch/abc123/'),
        SocialPlatform.facebook,
      );
      expect(
        UrlUtils.detectPlatform('https://www.instagram.com/p/C12345/'),
        SocialPlatform.instagram,
      );
      expect(
        UrlUtils.detectPlatform('https://vm.tiktok.com/abc/'),
        SocialPlatform.tiktok,
      );
      expect(
        UrlUtils.detectPlatform('https://www.snapchat.com/spotlight/abc'),
        SocialPlatform.snapchat,
      );
      expect(
        UrlUtils.detectPlatform('https://x.com/user/status/123'),
        SocialPlatform.x,
      );
      expect(
        UrlUtils.detectPlatform('https://www.pinterest.com/pin/123456789/'),
        SocialPlatform.pinterest,
      );
      expect(
        UrlUtils.detectPlatform('https://pinterest.co.uk/pin/my-pin--987654/'),
        SocialPlatform.pinterest,
      );
      expect(
        UrlUtils.detectPlatform('https://pin.it/abc123'),
        SocialPlatform.pinterest,
      );
      expect(
        UrlUtils.detectPlatform('https://www.linkedin.com/posts/alice_demo-123-abcd'),
        SocialPlatform.linkedin,
      );
      expect(
        UrlUtils.detectPlatform('https://www.linkedin.com/feed/update/urn:li:activity:7123/'),
        SocialPlatform.linkedin,
      );
      expect(
        UrlUtils.detectPlatform('https://lnkd.in/dXyZ123'),
        SocialPlatform.linkedin,
      );
      expect(
        UrlUtils.detectPlatform('https://cdn.example.com/photo.webp?size=orig'),
        SocialPlatform.direct,
      );
      expect(
        UrlUtils.detectPlatform('https://evil-youtube.com/watch?v=1'),
        isNull,
      );
    });

    test('validates and normalizes backend URLs', () {
      expect(UrlUtils.validateBackendUrl(''), isNotNull);
      expect(UrlUtils.validateBackendUrl('not-a-url'), isNotNull);
      expect(UrlUtils.validateBackendUrl('http://127.0.0.1:8000'), isNull);
      expect(
        UrlUtils.normalizeBackendUrl('http://127.0.0.1:8000/ '),
        'http://127.0.0.1:8000',
      );
    });
  });

  group('Formatters', () {
    test('formats sizes, speeds, durations, and ETA accurately', () {
      expect(Formatters.formatBytes(null), 'Unknown size');
      expect(Formatters.formatBytes(512), '512 B');
      expect(Formatters.formatBytes(1536), '1.50 KB');
      expect(Formatters.formatBytes(10 * 1024 * 1024), '10.0 MB');
      expect(Formatters.formatSpeed(2048), '2.00 KB/s');
      expect(Formatters.formatSpeed(null), '—');
      expect(Formatters.formatDuration(65), '01:05');
      expect(Formatters.formatDuration(3661), '01:01:01');
      expect(Formatters.formatEta(45), '00:45');
    });
  });

  group('Models JSON serialization', () {
    test('parses HealthStatus and ProcessorCapabilities', () {
      final health = HealthStatus.fromJson({
        'status': 'ok',
        'app': 'NexFetch',
        'version': '0.1.0',
        'environment': 'dev',
        'capabilities': {
          'ffmpeg_available': true,
          'ffprobe_available': true,
          'ffmpeg_version': 'ffmpeg 7.1',
          'supported_video_containers': ['mp4', 'webm'],
          'supported_audio_formats': ['mp3', 'flac'],
          'supported_image_formats': ['jpg', 'png'],
        },
      });
      expect(health.isHealthy, isTrue);
      expect(health.capabilities?.ffmpegAvailable, isTrue);
      expect(
        health.capabilities?.supportedVideoContainers,
        [VideoContainer.mp4, VideoContainer.webm],
      );
      expect(
        health.capabilities?.supportedAudioFormats,
        [AudioOutputFormat.mp3, AudioOutputFormat.flac],
      );
    });

    test('parses AnalysisResult capability helpers accurately', () {
      final result = AnalysisResult.fromJson({
        'metadata': {
          'title': 'Test Clip',
          'platform': 'tiktok',
          'media_type': 'video',
          'webpage_url': 'https://www.tiktok.com/@u/video/1',
        },
        'available_resolutions': [
          {
            'height': 1080,
            'label': '1080p',
            'has_progressive': true,
            'requires_merge': false,
            'merged_containers': <String>[],
          },
        ],
        'video_formats': [
          {
            'format_id': 'h264',
            'ext': 'mp4',
            'resolution_label': '1080p',
            'height': 1080,
            'stream_type': 'progressive',
            'has_audio': true,
            'requires_merge': false,
            'downloadable_now': true,
          },
        ],
        'audio_conversion_options': [
          {
            'format': 'mp3',
            'lossless': false,
            'available_bitrates_kbps': [128, 192],
            'max_source_bitrate_kbps': 192,
            'recommended_bitrate_kbps': 192,
          },
        ],
      });

      expect(result.hasVideoWithAudio, isTrue);
      expect(result.hasVideoOnly, isFalse);
      expect(result.hasAudioOptions, isTrue);
      expect(result.hasSingleImage, isFalse);
      expect(result.hasGallery, isFalse);
      expect(result.metadata.platform, SocialPlatform.tiktok);
    });

    test('DownloadRequest omits null fields and DownloadTask parses items', () {
      const req = DownloadRequest(
        url: 'https://www.youtube.com/watch?v=1',
        mode: DownloadMode.audio,
        audioOutputFormat: AudioOutputFormat.mp3,
        audioBitrateKbps: 192,
      );
      final map = req.toJson();
      expect(map['mode'], 'audio');
      expect(map['audio_output_format'], 'mp3');
      expect(map['audio_bitrate_kbps'], 192);
      expect(map.containsKey('video_container'), isFalse);
      expect(map.containsKey('image_ids'), isFalse);

      final task = DownloadTask.fromJson({
        'id': 'dl-1',
        'url': 'https://instagram.com/p/1',
        'platform': 'instagram',
        'mode': 'gallery',
        'status': 'completed',
        'file_count': 2,
        'failed_count': 0,
        'progress': {'percentage': 100.0, 'downloaded_bytes': 2048},
        'items': [
          {
            'index': 0,
            'filename': '01.jpg',
            'file_size': 1024,
            'media_type': 'image',
            'status': 'completed',
          },
        ],
        'created_at': '2026-12-31T10:00:00Z',
        'updated_at': '2026-12-31T10:00:05Z',
      });
      expect(task.status, DownloadStatus.completed);
      expect(task.canDelete, isTrue);
      expect(task.canCancel, isFalse);
      expect(task.items.single.filename, '01.jpg');
    });
  });

  group('ApiException', () {
    test('maps backend domain error codes and connection errors cleanly', () {
      final req = RequestOptions(path: '/api/v1/analyze');
      final connErr = ApiException.fromDioException(
        DioException.connectionError(requestOptions: req, reason: 'refused'),
      );
      expect(connErr.isConnectionError, isTrue);
      expect(connErr.code, 'CONNECTION_UNAVAILABLE');

      final rateErr = ApiException.fromDioException(
        DioException(
          requestOptions: req,
          type: DioExceptionType.badResponse,
          response: Response(
            requestOptions: req,
            statusCode: 429,
            data: {
              'error': {
                'code': 'RATE_LIMITED',
                'message': 'Too many requests',
              },
            },
          ),
        ),
      );
      expect(rateErr.code, 'RATE_LIMITED');
      expect(rateErr.statusCode, 429);
      expect(
        rateErr.message,
        'Too many requests right now. Please wait a moment and try again.',
      );
    });
  });
}
