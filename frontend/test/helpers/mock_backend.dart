import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

typedef JsonMap = Map<String, dynamic>;

/// Deterministic in-memory Dio adapter simulating the Social DX REST API v1.
class MockSocialDxAdapter implements HttpClientAdapter {
  MockSocialDxAdapter({
    this.ffmpegAvailable = true,
    this.backendOffline = false,
  });

  bool ffmpegAvailable;
  bool backendOffline;

  final List<JsonMap> _tasks = [];
  final List<JsonMap> recordedAnalyzePayloads = [];
  final List<JsonMap> recordedDownloadPayloads = [];
  final List<JsonMap> recordedSettingsUpdates = [];
  final JsonMap _backendSettings = {
    'theme_mode': 'dark',
    'locale': 'en',
    'default_video_container': null,
    'default_video_quality': null,
    'default_audio_format': null,
    'default_audio_bitrate_kbps': null,
    'default_image_format': null,
    'max_concurrent_downloads': 3,
    'organize_by_platform': true,
    'organize_by_media_type': false,
    'instagram_auth_mode': 'none',
    'instagram_cookies_file': null,
    'instagram_browser': null,
    'instagram_has_session_id': false,
    'download_dir_name': 'downloads',
    'history_persistence': 'sqlite',
    'updated_at': DateTime.now().toUtc().toIso8601String(),
  };
  int _nextTaskId = 1;

  void seedTasks(List<JsonMap> tasks) {
    _tasks
      ..clear()
      ..addAll(tasks.map((t) => Map<String, dynamic>.from(t)));
  }

  List<JsonMap> get tasks => List.unmodifiable(_tasks);

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    if (backendOffline) {
      throw DioException.connectionError(
        requestOptions: options,
        reason: 'Simulated offline backend',
      );
    }

    final path = options.path;
    final method = options.method.toUpperCase();

    if (method == 'GET' && path == '/api/v1/health') {
      return _jsonResponse(200, {
        'status': 'ok',
        'app': 'NexFetch',
        'version': '1.0.0',
        'environment': 'test',
        'history_persistence': 'sqlite',
        'capabilities': _capabilitiesPayload(),
      });
    }

    if (method == 'GET' && path == '/api/v1/settings') {
      return _jsonResponse(200, Map<String, dynamic>.from(_backendSettings));
    }

    if (method == 'PUT' && path == '/api/v1/settings') {
      final patch = (options.data as Map<String, dynamic>?) ?? const {};
      recordedSettingsUpdates.add(Map<String, dynamic>.from(patch));
      for (final entry in patch.entries) {
        if (entry.key == 'instagram_session_id') {
          if (entry.value != null && entry.value.toString().trim().isNotEmpty) {
            _backendSettings['instagram_has_session_id'] = true;
          }
          continue;
        }
        if (entry.key == 'clear_instagram_session_id') {
          if (entry.value == true) {
            _backendSettings['instagram_has_session_id'] = false;
          }
          continue;
        }
        _backendSettings[entry.key] = entry.value;
      }
      _backendSettings['updated_at'] = DateTime.now().toUtc().toIso8601String();
      return _jsonResponse(200, Map<String, dynamic>.from(_backendSettings));
    }

    if (method == 'GET' && path == '/api/v1/capabilities') {
      return _jsonResponse(200, _capabilitiesPayload());
    }

    if (method == 'GET' && path == '/api/v1/platforms') {
      return _jsonResponse(200, {
        'supported_platforms': [
          'youtube',
          'facebook',
          'instagram',
          'tiktok',
          'snapchat',
          'x',
          'pinterest',
          'linkedin',
        ],
        'platforms': [
          {
            'platform': 'youtube',
            'display_name': 'YouTube',
            'supported': true,
            'implemented': true,
            'status': 'active',
            'media_types': ['video', 'audio'],
            'limitations': <String>[],
            'notes': 'Public YouTube videos via yt-dlp.',
          },
          {
            'platform': 'instagram',
            'display_name': 'Instagram',
            'supported': true,
            'implemented': true,
            'status': 'active',
            'media_types': ['video', 'image', 'collection'],
            'limitations': ['Public posts/reels/carousels only'],
            'notes': 'Carousels preserve original item ordering.',
          },
          {
            'platform': 'snapchat',
            'display_name': 'Snapchat',
            'supported': true,
            'implemented': true,
            'status': 'partial',
            'media_types': ['video'],
            'limitations': ['Spotlight and public links only'],
            'notes': 'Private stories are not accessible.',
          },
          {
            'platform': 'pinterest',
            'display_name': 'Pinterest',
            'supported': true,
            'implemented': true,
            'status': 'active',
            'media_types': ['video', 'image', 'collection'],
            'limitations': <String>[],
            'notes': 'Supports video pins and high-res image pins.',
          },
          {
            'platform': 'linkedin',
            'display_name': 'LinkedIn',
            'supported': true,
            'implemented': true,
            'status': 'active',
            'media_types': ['video', 'image', 'collection'],
            'limitations': <String>[],
            'notes': 'Supports public videos, images, and carousels.',
          },
        ],
      });
    }

    if (method == 'POST' && path == '/api/v1/analyze') {
      final data = (options.data as Map<String, dynamic>?) ?? const {};
      recordedAnalyzePayloads.add(Map<String, dynamic>.from(data));
      final url = data['url']?.toString() ?? '';

      if (url.contains('private-post')) {
        return _jsonResponse(403, {
          'error': {
            'code': 'RESTRICTED_CONTENT',
            'message': 'This media is private or requires login.',
          },
        });
      }

      if (url.contains('instagram.com/p/restricted') &&
          _backendSettings['instagram_auth_mode'] == 'none') {
        return _jsonResponse(403, {
          'error': {
            'code': 'RESTRICTED_CONTENT',
            'message':
                'This Instagram content is private or requires authentication. Configure Instagram Authentication in Settings to retry.',
            'details': {
              'platform': 'instagram',
              'auth_configurable': true,
              'auth_configured': false,
            },
          },
        });
      }

      if (url.contains('instagram.com')) {
        return _jsonResponse(200, carouselAnalysisFixture(url));
      }

      return _jsonResponse(
        200,
        youtubeAnalysisFixture(url, ffmpegAvailable: ffmpegAvailable),
      );
    }

    if (method == 'GET' && path == '/api/v1/downloads') {
      final statusFilter = options.queryParameters['status']?.toString();
      final filtered = statusFilter == null
          ? _tasks
          : _tasks.where((t) => t['status'] == statusFilter).toList();
      return _jsonResponse(200, {
        'items': filtered,
        'total': filtered.length,
      });
    }

    if (method == 'POST' && path == '/api/v1/downloads') {
      final data = (options.data as Map<String, dynamic>?) ?? const {};
      recordedDownloadPayloads.add(Map<String, dynamic>.from(data));
      final id = 'task-${_nextTaskId++}';
      final now = DateTime.now().toUtc().toIso8601String();
      final created = <String, dynamic>{
        'id': id,
        'url': data['url'] ?? 'https://www.youtube.com/watch?v=test',
        'platform': (data['url']?.toString().contains('instagram.com') ?? false)
            ? 'instagram'
            : 'youtube',
        'title': data['filename'] ?? 'Mocked Social Media Download',
        'format_id': data['format_id'],
        'mode': data['mode'] ?? 'video',
        'output_format': data['video_container'] ??
            data['audio_output_format'] ??
            data['image_format'] ??
            'mp4',
        'status': 'downloading',
        'progress': {
          'percentage': 42.5,
          'downloaded_bytes': 4250000,
          'total_bytes': 10000000,
          'speed_bytes_per_sec': 1250000.0,
          'eta_seconds': 5,
        },
        'file_count': (data['image_ids'] as List?)?.length ?? 1,
        'failed_count': 0,
        'items': <JsonMap>[],
        'warnings': <String>[],
        'created_at': now,
        'updated_at': now,
      };
      _tasks.insert(0, created);
      return _jsonResponse(202, created);
    }

    if (method == 'POST' && path == '/api/v1/downloads/clear-history') {
      final rawData = options.data;
      final data = rawData is Map ? rawData : const <dynamic, dynamic>{};
      final statusFilter = data['status']?.toString();
      final before = _tasks.length;
      _tasks.removeWhere((t) {
        final s = t['status'];
        final isTerminal =
            s == 'completed' || s == 'failed' || s == 'cancelled';
        return isTerminal && (statusFilter == null || s == statusFilter);
      });
      return _jsonResponse(200, {'deleted_count': before - _tasks.length});
    }

    final renameMatch =
        RegExp(r'^/api/v1/downloads/([^/]+)/rename$').firstMatch(path);
    if (method == 'POST' && renameMatch != null) {
      final id = renameMatch.group(1)!;
      final task = _findTask(id);
      if (task == null) {
        return _jsonResponse(404, {
          'error': {'code': 'NOT_FOUND', 'message': 'Task not found'},
        });
      }
      final data = (options.data as Map<String, dynamic>?) ?? const {};
      final stem = (data['filename']?.toString() ?? 'renamed').trim();
      final ext = (task['output_format']?.toString() ?? 'mp4');
      final nextName = '$stem.$ext';
      task['filename'] = nextName;
      task['relative_path'] = '${task['platform']}/$nextName';
      task['updated_at'] = DateTime.now().toUtc().toIso8601String();
      return _jsonResponse(200, task);
    }

    final cancelMatch =
        RegExp(r'^/api/v1/downloads/([^/]+)/cancel$').firstMatch(path);
    if (method == 'POST' && cancelMatch != null) {
      final id = cancelMatch.group(1)!;
      final task = _findTask(id);
      if (task == null) {
        return _jsonResponse(404, {
          'error': {'code': 'NOT_FOUND', 'message': 'Task not found'},
        });
      }
      task['status'] = 'cancelled';
      task['updated_at'] = DateTime.now().toUtc().toIso8601String();
      return _jsonResponse(200, task);
    }

    final retryMatch =
        RegExp(r'^/api/v1/downloads/([^/]+)/retry$').firstMatch(path);
    if (method == 'POST' && retryMatch != null) {
      final id = retryMatch.group(1)!;
      final task = _findTask(id);
      if (task == null) {
        return _jsonResponse(404, {
          'error': {'code': 'NOT_FOUND', 'message': 'Task not found'},
        });
      }
      task['status'] = 'queued';
      task['error_code'] = null;
      task['error_message'] = null;
      task['progress'] = {
        'percentage': 0.0,
        'downloaded_bytes': 0,
        'total_bytes': 10000000,
      };
      task['updated_at'] = DateTime.now().toUtc().toIso8601String();
      return _jsonResponse(200, task);
    }

    final byIdMatch = RegExp(r'^/api/v1/downloads/([^/]+)$').firstMatch(path);
    if (byIdMatch != null) {
      final id = byIdMatch.group(1)!;
      final idx = _tasks.indexWhere((t) => t['id'] == id);
      if (idx == -1) {
        return _jsonResponse(404, {
          'error': {'code': 'NOT_FOUND', 'message': 'Task not found'},
        });
      }
      if (method == 'GET') {
        return _jsonResponse(200, _tasks[idx]);
      }
      if (method == 'DELETE') {
        _tasks.removeAt(idx);
        return ResponseBody.fromString('', 204);
      }
    }

    return _jsonResponse(404, {
      'error': {'code': 'NOT_FOUND', 'message': 'Unknown route $path'},
    });
  }

  JsonMap? _findTask(String id) {
    for (final t in _tasks) {
      if (t['id'] == id) return t;
    }
    return null;
  }

  JsonMap _capabilitiesPayload() => {
        'ffmpeg_available': ffmpegAvailable,
        'ffprobe_available': ffmpegAvailable,
        'ffmpeg_version': ffmpegAvailable ? 'ffmpeg 7.1' : null,
        'supported_video_containers':
            ffmpegAvailable ? ['mp4', 'webm', 'mkv'] : <String>[],
        'supported_audio_formats': ffmpegAvailable
            ? ['mp3', 'm4a', 'wav', 'flac', 'opus']
            : <String>[],
        'supported_image_formats': ['jpg', 'png', 'webp'],
      };

  static ResponseBody _jsonResponse(int statusCode, JsonMap body) {
    return ResponseBody.fromString(
      jsonEncode(body),
      statusCode,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );
  }

  static JsonMap youtubeAnalysisFixture(
    String url, {
    bool ffmpegAvailable = true,
  }) {
    return {
      'metadata': {
        'media_id': 'dQw4w9WgXcQ',
        'title': 'NexFetch Sample Video',
        'description': 'Mocked sample media for deterministic testing.',
        'thumbnail': null,
        'duration_seconds': 212.0,
        'author': 'NexFetch Channel',
        'author_username': '@socialdx',
        'upload_date': '2026-10-01',
        'platform': 'youtube',
        'media_type': 'video',
        'webpage_url': url,
        'is_live': false,
        'is_animated_gif': false,
        'filesize_estimate': 28000000,
      },
      'available_resolutions': [
        {
          'height': 1080,
          'label': '1080p',
          'has_progressive': false,
          'requires_merge': true,
          'merged_containers':
              ffmpegAvailable ? ['mp4', 'mkv'] : <String>[],
        },
        {
          'height': 720,
          'label': '720p',
          'has_progressive': true,
          'requires_merge': false,
          'merged_containers': <String>[],
        },
      ],
      'available_containers': ['mp4'],
      'video_download_modes': ffmpegAvailable
          ? ['progressive', 'video_only', 'merged']
          : ['progressive', 'video_only'],
      'supported_video_containers':
          ffmpegAvailable ? ['mp4', 'webm', 'mkv'] : <String>[],
      'video_formats': [
        {
          'format_id': '137',
          'ext': 'mp4',
          'resolution_label': '1080p',
          'width': 1920,
          'height': 1080,
          'fps': 30.0,
          'vcodec': 'avc1',
          'acodec': 'none',
          'stream_type': 'video_only',
          'has_audio': false,
          'requires_merge': true,
          'downloadable_now': ffmpegAvailable,
          'filesize_approx': 25000000,
        },
        {
          'format_id': '22',
          'ext': 'mp4',
          'resolution_label': '720p',
          'width': 1280,
          'height': 720,
          'fps': 30.0,
          'vcodec': 'avc1',
          'acodec': 'mp4a',
          'stream_type': 'progressive',
          'has_audio': true,
          'requires_merge': false,
          'downloadable_now': true,
          'filesize': 14000000,
        },
      ],
      'audio_formats': [
        {
          'format_id': '140',
          'ext': 'm4a',
          'acodec': 'mp4a',
          'abr': 192.0,
          'asr': 44100,
          'filesize': 3200000,
        },
      ],
      'audio_conversion_options': ffmpegAvailable
          ? [
              {
                'format': 'mp3',
                'lossless': false,
                'available_bitrates_kbps': [128, 192],
                'max_source_bitrate_kbps': 192.0,
                'recommended_bitrate_kbps': 192,
              },
              {
                'format': 'flac',
                'lossless': true,
                'available_bitrates_kbps': <int>[],
              },
            ]
          : <JsonMap>[],
      'audio_quality_notice':
          'Converting audio to a higher bitrate does not improve original source quality.',
      'image_formats': <JsonMap>[],
      'gallery_items': <JsonMap>[],
      'warnings': <String>[],
    };
  }

  static JsonMap carouselAnalysisFixture(String url) {
    return {
      'metadata': {
        'media_id': 'insta_carousel_1',
        'title': 'Instagram Travel Carousel',
        'author': 'Traveler',
        'author_username': '@traveler',
        'platform': 'instagram',
        'media_type': 'collection',
        'webpage_url': url,
        'is_live': false,
        'is_animated_gif': false,
      },
      'available_resolutions': <JsonMap>[],
      'available_containers': <String>[],
      'video_download_modes': <String>[],
      'supported_video_containers': <String>[],
      'video_formats': <JsonMap>[],
      'audio_formats': <JsonMap>[],
      'audio_conversion_options': <JsonMap>[],
      'image_formats': [
        {
          'format_id': 'slide_0',
          'ext': 'jpg',
          'index': 0,
          'title': 'Slide One',
          'width': 1080,
          'height': 1350,
          'available_output_formats': ['jpg', 'png', 'webp'],
        },
        {
          'format_id': 'slide_1',
          'ext': 'jpg',
          'index': 1,
          'title': 'Slide Two',
          'width': 1080,
          'height': 1350,
          'available_output_formats': ['jpg', 'png', 'webp'],
        },
      ],
      'gallery_items': [
        {
          'item_id': 'slide_0',
          'index': 0,
          'media_type': 'image',
          'ext': 'jpg',
          'title': 'Slide One',
          'width': 1080,
          'height': 1350,
        },
        {
          'item_id': 'slide_1',
          'index': 1,
          'media_type': 'image',
          'ext': 'jpg',
          'title': 'Slide Two',
          'width': 1080,
          'height': 1350,
        },
      ],
      'warnings': ['Public Instagram carousel post.'],
    };
  }
}
