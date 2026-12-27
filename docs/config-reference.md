# Config reference

Generated from the config dataclasses' own field metadata (name, type, default, required, secret, help text) - see `scripts/generate_config_reference.py`. Never hand-edit this file; re-run that script instead.

For a narrative, worked-example config with prose explanations and cross-references, see `config.example.yaml` in the project root instead - this file is a flat lookup table, not a guide.

## General settings

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `poll_interval_seconds` | int | `5` |  |  |  |
| `rotation_interval_seconds` | int | `30` |  |  |  |
| `priority` | list | `[]` |  |  |  |
| `idle_priority` | list | `[]` |  |  |  |
| `idle_mode` | str | `'priority'` |  |  | One of: priority, random. |
| `backoff_initial_seconds` | int | `30` |  |  |  |
| `backoff_max_seconds` | int | `300` |  |  |  |
| `nothing_playing_grace_seconds` | float | `2` |  |  |  |

## Cache

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `dir` | str | `'./cache'` |  |  | A folder path on this machine (inside the container, if running under Docker). |
| `max_age_days` | int | `30` |  |  |  |
| `idle_max_age_hours` | int | `48` |  |  |  |
| `min_width` | int | `640` |  |  |  |
| `min_height` | int | `480` |  |  |  |
| `max_music_mb` | int | `500` |  |  |  |

## Playback History

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `True` |  |  | Turn this on to start using it. |
| `db_path` | str | `'./library/history.db'` |  |  |  |
| `max_entries` | int | `1000` |  |  |  |
| `dedupe_window_seconds` | int | `600` |  |  |  |

## Music Library Cache

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `db_path` | str | `'./library/library.db'` |  |  |  |
| `max_age_days` | int | `30` |  |  |  |

## Artwork Overrides

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `True` |  |  | Turn this on to start using it. |
| `dir` | str | `'./overrides'` |  |  | A folder path on this machine (inside the container, if running under Docker). |

## Poster Store

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `True` |  |  | Turn this on to start using it. |
| `dir` | str | `'./posters'` |  |  | A folder path on this machine (inside the container, if running under Docker). |

## Alerts

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `webhook_url` | str | `''` |  |  |  |
| `error_threshold_seconds` | int | `300` |  |  |  |
| `repeat_interval_seconds` | int | `3600` |  |  |  |

## Authentication

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `username` | str | `''` |  |  | Login username, if this service requires one. |
| `password` | str | `` |  | ✓ | Login password, if this service requires one. |

## Logging

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `level` | str | `'INFO'` |  |  | One of: DEBUG, INFO, WARNING, ERROR, CRITICAL. |
| `file` | str | `''` |  |  |  |
| `max_bytes` | int | `1000000` |  |  |  |
| `backup_count` | int | `3` |  |  |  |

## Unified Media Data Cache

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `path` | str | `'./mediadata'` |  |  |  |
| `cache_first` | bool | `True` |  |  |  |
| `max_disk_mb` | int | `2000` |  |  |  |

## Media sources

### Sources → Apple TV

Detects what's playing on an Apple TV via tvOS's now-playing API. Needs a one-time pairing (below).

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` |  |  | The device or server's hostname or IP address on your network. |
| `companion_credentials` | str | `` |  | ✓ |  |
| `mrp_credentials` | str | `` |  | ✓ |  |
| `airplay_credentials` | str | `` |  | ✓ |  |

### Sources → Browser extension

Receives now-playing info pushed by the companion browser extension (YouTube, Spotify Web, Netflix, Disney+, SVT Play, Plex Web) over a WebSocket connection.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'0.0.0.0'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8096` |  |  | The network port it listens on - the default is usually correct. |
| `token` | str | `` |  | ✓ | An access token from the service's own website or app. |
| `timeout` | float | `10.0` |  |  |  |

### Sources → Chromecast / Google Cast

Polls Cast-compatible devices (Chromecasts, Google/Android TVs, smart speakers) directly by IP address.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `device_ips` | list | `[]` |  |  | One IP address per line. |
| `ignore_apps` | list | `['Backdrop', 'Default Media Receiver']` |  |  | Cast app names to ignore (e.g. screensaver apps). Also list any Nest Hub used as an output here, to avoid it detecting its own cast image as "now playing". |

### Sources → Emby

Reads now-playing sessions from an Emby media server.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8096` |  |  | The network port it listens on - the default is usually correct. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Sources → foobar2000

Reads now-playing info from foobar2000 via the Beefweb Remote Control plugin.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8888` |  |  | The network port it listens on - the default is usually correct. |
| `api_type` | str | `'beefweb'` |  |  |  |
| `timeout` | float | `5.0` |  |  |  |

### Sources → Home Assistant

Tracks media_player entity state from Home Assistant over its WebSocket API - useful for a device HA already tracks that mediainfo can't read directly.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8123` |  |  | The network port it listens on - the default is usually correct. |
| `use_ssl` | bool | `False` |  |  |  |
| `token` | str | `` | ✓ | ✓ | An access token from the service's own website or app. |
| `entity_id` | str | `''` |  |  | The media_player entity to track, e.g. media_player.apple_tv_4k - find it under Settings → Devices & Services → Entities in Home Assistant. Leave blank to track every media_player entity and report whichever one is playing. |

### Sources → Jellyfin

Reads now-playing sessions from a Jellyfin media server.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8096` |  |  | The network port it listens on - the default is usually correct. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Sources → Kodi

Reads now-playing info from a Kodi media center over its JSON-RPC API.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8080` |  |  | The network port it listens on - the default is usually correct. |
| `username` | str | `''` |  |  | Login username, if this service requires one. |
| `password` | str | `` |  | ✓ | Login password, if this service requires one. |

### Sources → Logitech Media Server

Reads now-playing info from a Logitech Media Server (Squeezebox) via its JSON-RPC API. Set player_id if you have more than one player.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `9000` |  |  | The network port it listens on - the default is usually correct. |
| `player_id` | str | `''` |  |  |  |
| `timeout` | float | `5.0` |  |  |  |

### Sources → Mopidy

Reads now-playing info from a Mopidy music server over its JSON-RPC API - works regardless of which Mopidy backend (Spotify, local files, ...) is actually playing.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `6680` |  |  | The network port it listens on - the default is usually correct. |
| `timeout` | float | `5.0` |  |  |  |

### Sources → MPD (Music Player Daemon)

Reads now-playing info from an MPD server, and its embedded/folder cover art when available.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `6600` |  |  | The network port it listens on - the default is usually correct. |
| `password` | str | `` |  | ✓ | Login password, if this service requires one. |
| `timeout` | float | `5.0` |  |  |  |

### Sources → Plex

Reads now-playing sessions from a Plex Media Server.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `32400` |  |  | The network port it listens on - the default is usually correct. |
| `token` | str | `` | ✓ | ✓ | An access token from the service's own website or app. |

### Sources → Nvidia Shield (Android TV)

Reads the foreground app on an Android TV device (e.g. Nvidia Shield) over ADB.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `5555` |  |  | The network port it listens on - the default is usually correct. |
| `adb_key_path` | str | `` |  | ✓ | Generated automatically on first run if missing - accept the authorization prompt on the device's screen. |

### Sources → Sonos

Reads what's playing on Sonos speakers on your network.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `speaker_ips` | list | `[]` |  |  | One IP address per line - any single speaker can reveal your whole Sonos household. |
| `blacklist` | list | `[]` |  |  |  |

### Sources → Spotify

Reads your current Spotify playback via the Spotify Web API.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `client_id` | str | `''` | ✓ |  |  |
| `client_secret` | str | `` | ✓ | ✓ |  |
| `redirect_uri` | str | `'http://127.0.0.1:8888/callback'` |  |  | Must exactly match the redirect URI registered in your Spotify developer dashboard app. Spotify doesn't accept localhost - use 127.0.0.1. |
| `cache_path` | str | `'./spotify_cache/token.json'` |  |  |  |

### Sources → Vinyl recognition

Identifies vinyl records played through a connected turntable, via the vinyl_recognizer service.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8091` |  |  | The network port it listens on - the default is usually correct. |

### Sources → VLC

Reads now-playing info from VLC media player via its built-in web/HTTP interface.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8080` |  |  | The network port it listens on - the default is usually correct. |
| `password` | str | `` | ✓ | ✓ | Login password, if this service requires one. |
| `timeout` | float | `5.0` |  |  |  |

### Sources → YouTube (Android TV)

Reads the YouTube app's now-playing state on an Android TV device over ADB.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `5555` |  |  | The network port it listens on - the default is usually correct. |
| `adb_key_path` | str | `` |  | ✓ | Generated automatically on first run if missing. Use a different key file than sources.shield if pointed at the same device. |


## Idle screen sources

### Idle → Art pictures

Shows public-domain artworks from the Art Institute of Chicago's open collection while idle - no API key needed.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `rotation_interval_seconds` | int | `300` |  |  |  |
| `batch_size` | int | `10` |  |  |  |

### Idle → Last.fm scrobble history

Shows album art from your recent Last.fm listening history while idle.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `api_key` | str | `` |  | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |
| `username` | str | `''` |  |  | Login username, if this service requires one. |
| `batch_size` | int | `10` |  |  |  |
| `rotation_interval_seconds` | int | `300` |  |  |  |

### Idle → Local music library

Shows album art for random albums from your local music library while idle.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `batch_size` | int | `10` |  |  |  |
| `rotation_interval_seconds` | int | `300` |  |  |  |

### Idle → Local folder

Shows pictures from a local folder (e.g. your own photos) while idle.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `dir` | str | `'./wallpapers'` |  |  | Each subfolder here is treated as one destination - one is picked at random each refresh. |
| `rotation_interval_seconds` | int | `300` |  |  |  |
| `batch_size` | int | `15` |  |  | Number of pictures to pick per refresh, from within the chosen destination. |

### Idle → Pexels photos

Shows photos from Pexels matching your search queries while idle.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `queries` | str | `''` |  |  | Comma-separated search terms, e.g. "nature,ocean,mountains". |
| `rotation_interval_seconds` | int | `300` |  |  |  |
| `batch_size` | int | `10` |  |  |  |
| `api_key` | str | `` |  | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Idle → Unsplash photos

Shows photos from Unsplash matching your search queries while idle.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `queries` | str | `''` |  |  | Comma-separated search terms, e.g. "nature,ocean,mountains". |
| `rotation_interval_seconds` | int | `300` |  |  |  |
| `batch_size` | int | `10` |  |  |  |
| `access_key` | str | `` |  | ✓ |  |


## Displays & outputs

### Outputs → Configuration UI

This web page - lets you edit configuration and check status from a browser.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `ui` | str | `'form'` |  |  | One of: form, dashboard. |
| `quiz_password` | str | `` |  | ✓ |  |

### Outputs → ESP32 display

Serves the current album art pre-sized for a small ESP32 screen (e.g. Waveshare ESP32-S3-Touch-LCD-4) running ESPHome.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `width` | int | `480` |  |  | Screen width in pixels. 480 for the Waveshare ESP32-S3-Touch-LCD-4. |
| `height` | int | `480` |  |  | Screen height in pixels. 480 for the Waveshare ESP32-S3-Touch-LCD-4. |
| `fit` | str | `'contain'` |  |  | "contain" shows the whole image with black bars if its shape differs from the screen; "cover" fills the screen and crops the edges. One of: contain, cover. |
| `jpeg_quality` | int | `85` |  |  | JPEG quality from 1 to 95. Lower gives smaller files that load faster on the display. |
| `show_idle_images` | bool | `False` |  |  | Show idle wallpapers while nothing plays. Leave off to let the display switch its backlight off instead. |
| `keep_first_image` | bool | `False` |  |  | Keep the first cover shown for a track (usually the speaker's own, e.g. Sonos') until the track changes, instead of switching to a cover found online and rotating between images. |
| `idle_clock` | bool | `False` |  |  | Show a Swedish word clock ("klockan är fem i halv tre") while nothing is playing, instead of a dark screen or idle wallpapers. To turn it off at night, set the hours this display is active. |
| `idle_clock_theme` | str | `'plain'` |  |  | "plain" is warm white letters on black; "neon" is glowing pink and cyan neon tubes on a dark brick wall. One of: plain, neon. |
| `idle_clock_12h` | bool | `False` |  |  | Use a 12-hour clock: the afternoon reads the classic way too ("fem i halv tre" at 14:25) instead of digitally ("fjorton tjugofem"). |
| `idle_clock_phrase` | str | `'tjugo'` |  |  | "tjugo" says "tjugo över tre" / "tjugo i fyra" at :20 and :40; "halv" says "tio i halv fyra" / "tio över halv fyra". One of: tjugo, halv. |
| `idle_clock_header_case` | str | `'upper'` |  |  | How the word clock writes "Klockan är": all capitals ("KLOCKAN ÄR") or with only the first letter capital ("Klockan är"). One of: upper, sentence. |
| `idle_clock_time_case` | str | `'upper'` |  |  | How the word clock writes the time: all capitals ("FEM I HALV TRE") or with only the first letter capital ("Fem i halv tre"). One of: upper, sentence. |

### Outputs → RSS/Atom feed

Publishes now-playing info as an RSS/Atom feed for podcast/feed readers.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `title` | str | `'Now Playing'` |  |  |  |

### Outputs → Folder export

Mirrors the current artwork/poster into a local folder, for other tools to pick up.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `dir` | str | `'./artwork'` |  |  | A folder path on this machine (inside the container, if running under Docker). |

### Outputs → Info page

A simple full-screen now-playing info page in a browser.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `transition_exclude` | list | `[]` |  |  | One of: fade, slide-left, slide-right, slide-up, slide-down, zoom. |

### Outputs → MQTT

Publishes now-playing events to an MQTT broker - handy for a Home Assistant integration.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `1883` |  |  | The network port it listens on - the default is usually correct. |
| `topic` | str | `'mediainfo/now_playing'` |  |  | The MQTT topic to publish now-playing events to. |
| `client_id` | str | `'mediainfo'` |  |  |  |
| `username` | str | `''` |  |  | Login username, if this service requires one. |
| `password` | str | `` |  | ✓ | Login password, if this service requires one. |
| `qos` | int | `0` |  |  | 0 = at most once, 1 = at least once, 2 = exactly once. 0 is fine for most setups. |
| `retain` | bool | `True` |  |  |  |
| `ha_discovery` | bool | `False` |  |  | Automatically add a mediainfo device with now-playing sensors to Home Assistant. |
| `ha_discovery_prefix` | str | `'homeassistant'` |  |  |  |

### Outputs → Google Nest Hub

Casts the current artwork to a Google Nest Hub or other Cast-compatible display.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `device_ip` | str | `''` | ✓ |  | The device's IP address on your network. |
| `server_host` | str | `''` | ✓ |  |  |

### Outputs → Divoom Pixoo64

Sends the current artwork to a Divoom Pixoo64, the 64×64 LED display.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `ip` | str | `''` | ✓ |  | The device's IP address on your network. |
| `preview_path` | str | `''` |  |  |  |
| `screen_off_hours` | str | `''` |  |  | Turn the panel off during this daily window, e.g. 23:00-07:00. Leave both times empty to always keep it on. |
| `brightness_schedule` | list | `[]` |  |  |  |
| `crop_strategy` | str | `'automatic'` |  |  | How to pick the square crop before downscaling. "automatic" biases toward the top third for portrait sources (posters/covers) and centers otherwise. One of: automatic, center, poster_top. |
| `palette_size` | int | `24` |  |  | Number of colours in the final image's palette. Lower (8-16) gives bolder pixel-art blocks; higher (24-32) allows subtler gradients. |
| `dithering` | str | `'none'` |  |  | "none" gives bold, clean colour blocks (recommended for small displays). "ordered" is subtler; "floyd_steinberg" is heavier and can look noisy at 16×16. One of: none, ordered, floyd_steinberg. |
| `contrast_boost` | str | `'medium'` |  |  | Contrast applied before downscaling, so colours stay punchy at low resolution. One of: off, low, medium, high. |
| `saturation_boost` | str | `'medium'` |  |  | Saturation applied before downscaling. One of: off, low, medium, high. |
| `dark_image_boost` | bool | `True` |  |  | Lift brightness on naturally dark artwork so it isn't mostly black on the LEDs. |
| `pixel_art_mode` | bool | `True` |  |  | Downsample in two stages for crisp, intentional pixel blocks instead of a single blurrier resize. |
| `text_detection_enabled` | bool | `False` |  |  | Detect and remove small poster/cover text (credits, subtitles) before downscaling. Requires text_detection_model_path. |
| `text_detection_model_path` | str | `''` |  |  | Path to a frozen_east_text_detection.pb file (OpenCV's EAST text detector) - not bundled, you'll need to provide your own. |
| `remove_small_text` | bool | `True` |  |  | Remove small, non-essential detected text (credits, subtitles, track listings). |
| `preserve_large_logos` | bool | `True` |  |  | Keep large titles/logos that remain legible at the final LED size instead of removing them. |
| `text_removal_method` | str | `'inpaint'` |  |  | "inpaint" gives the best reconstruction; "soft_fill" needs no extra dependency; "crop_preference" nudges the crop to avoid text instead of editing pixels. One of: inpaint, soft_fill, crop_preference. |
| `max_logo_area_percent` | float | `25.0` |  |  | A detected text region larger than this is treated as too big to be a normal logo and left alone. |
| `idle_clock` | bool | `False` |  |  | Show a Swedish word clock ("klockan är fem i halv tre") while nothing is playing, instead of idle wallpapers or a black screen. |
| `idle_clock_theme` | str | `'plain'` |  |  | "plain" is warm white letters on black; "neon" is glowing pink and cyan neon tubes on a dark brick wall, like /ordklocka/neon. One of: plain, neon. |
| `idle_clock_12h` | bool | `False` |  |  | Use a 12-hour clock: the afternoon reads the classic way too ("fem i halv tre" at 14:25) instead of digitally ("fjorton tjugofem"). |
| `idle_clock_phrase` | str | `'tjugo'` |  |  | "tjugo" says "tjugo över tre" / "tjugo i fyra" at :20 and :40; "halv" says "tio i halv tre" / "tio över halv tre". One of: tjugo, halv. |
| `idle_clock_header_case` | str | `'upper'` |  |  | How the word clock writes "Klockan är": all capitals ("KLOCKAN ÄR") or with only the first letter capital ("Klockan är"). One of: upper, sentence. |
| `idle_clock_time_case` | str | `'upper'` |  |  | How the word clock writes the time: all capitals ("FEM I HALV TRE") or with only the first letter capital ("Fem i halv tre"). One of: upper, sentence. |
| `playing_clock_alternate_seconds` | int | `0` |  |  | While something is playing, switch between the album/poster artwork and the word clock, this many seconds each (60 = one minute of each). 0 shows only the artwork. Pixoo64 only. |
| `music_display` | str | `'auto'` |  |  | What the Pixoo64 shows while music plays: the album art only, album art and word clock taking turns (Alternate seconds each, a minute if that is 0), or only the word clock. Auto follows the older alternate settings. One of: auto, artwork, alternate, clock. |
| `movie_display` | str | `'auto'` |  |  | What the Pixoo64 shows while a movie plays: the poster only, poster and word clock taking turns, or only the word clock. Auto follows the older alternate settings. One of: auto, artwork, alternate, clock. |
| `episode_display` | str | `'auto'` |  |  | What the Pixoo64 shows while a TV series plays: the picture only, picture and word clock taking turns, or only the word clock. Auto follows the older alternate settings. One of: auto, artwork, alternate, clock. |
| `clock_only` | bool | `False` |  |  | Show only the word clock, also while something is playing - no album art, posters or wallpapers. Pixoo64 only. |
| `music_layout` | str | `'full'` |  |  | "full" lets the album art fill the screen; "split" writes the artist and song title across the top half in the word clock's letters and theme, with the album art shrunk into the bottom left quarter and a round clock in the bottom right. Names too long to fit scroll across the top instead. "banner" lets the album art fill the screen with the artist and title on a dark banner across the top two lines, scrolling when too long. "caption" shows the album art smaller (48x48) and centered on black, with the artist in small grey letters and the song title in white underneath, scrolling when too long. "slides" shows the album art full screen for 12 seconds, then the artist and song title full screen for 4, in colors taken from the album art; long names wrap onto more lines. "info" does the same with artist, song title and album on a line each; long names scroll if Server host is filled in, otherwise they wrap. Pixoo64 only. One of: full, split, banner, caption, slides, info. |
| `movie_layout` | str | `'full'` |  |  | "full" lets the poster fill the screen; "info" shows the poster for 12 seconds, then the movie's title and year. Long titles scroll if Server host is filled in, otherwise they wrap. Pixoo64 only. One of: full, info. |
| `episode_layout` | str | `'full'` |  |  | "full" lets the picture fill the screen; "info" shows the picture for 12 seconds, then the series, the episode title, and season and episode (s01e01). Long names scroll if Server host is filled in, otherwise they wrap. Pixoo64 only. One of: full, info. |
| `keep_first_image` | bool | `False` |  |  | Keep the first picture shown for a song, movie or episode (usually the player's own cover or poster) until something else plays, instead of rotating between all pictures found. |
| `music_text_case` | str | `'upper'` |  |  | How the split, banner, slides and info layouts write names, also for movies and TV series: all capitals ("HERE COMES THE SUN") or as the names are written ("Here Comes the Sun"). The caption layout always uses capitals. One of: upper, written. |
| `music_text_font` | str | `'clock'` |  |  | Which letters the split music layout uses for artist and title: the word clock's (with the theme's glow; the Pixoo's own text only scrolls names too long to fit) or always the Pixoo's own text (every character shown, still when it fits, scrolling when not). One of: clock, pixoo. |
| `server_host` | str | `''` |  |  | This computer's address on your home network (e.g. 192.168.1.40), Pixoo64 only. When set, the Pixoo fetches animations (scrolling titles, the slides layout) by itself as one GIF: they start much faster and long titles scroll smoothly. Leave empty to send animations picture by picture. |

### Outputs → Divoom Pixoo 16×16

Sends the current artwork, redrawn as pixel art, to a Divoom Pixoo 16×16 LED display.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `ip` | str | `''` | ✓ |  | The device's IP address on your network. |
| `preview_path` | str | `''` |  |  |  |
| `screen_off_hours` | str | `''` |  |  | Turn the panel off during this daily window, e.g. 23:00-07:00. Leave both times empty to always keep it on. |
| `brightness_schedule` | list | `[]` |  |  |  |
| `crop_strategy` | str | `'automatic'` |  |  | How to pick the square crop. "automatic" follows the subject, or with the legacy profile biases toward the top third of tall images. One of: automatic, center, poster_top. |
| `palette_size` | int | `24` |  |  | Number of colours in the final image's palette. Lower (8-16) gives bolder pixel-art blocks; higher (24-32) allows subtler gradients. |
| `dithering` | str | `'none'` |  |  | "none" gives bold, clean colour blocks (recommended for small displays). "ordered" is subtler; "floyd_steinberg" is heavier and can look noisy at 16×16. One of: none, ordered, floyd_steinberg. |
| `contrast_boost` | str | `'medium'` |  |  | Contrast applied before downscaling, so colours stay punchy at low resolution. One of: off, low, medium, high. |
| `saturation_boost` | str | `'medium'` |  |  | Saturation applied before downscaling. One of: off, low, medium, high. |
| `dark_image_boost` | bool | `True` |  |  | Lift brightness on naturally dark artwork so it isn't mostly black on the LEDs. |
| `pixel_art_mode` | bool | `True` |  |  | Downsample in two stages for crisp, intentional pixel blocks instead of a single blurrier resize. |
| `text_detection_enabled` | bool | `False` |  |  | Detect and remove small poster/cover text (credits, subtitles) before downscaling. Requires text_detection_model_path. |
| `text_detection_model_path` | str | `''` |  |  | Path to a frozen_east_text_detection.pb file (OpenCV's EAST text detector) - not bundled, you'll need to provide your own. |
| `remove_small_text` | bool | `True` |  |  | Remove small, non-essential detected text (credits, subtitles, track listings). |
| `preserve_large_logos` | bool | `True` |  |  | Keep large titles/logos that remain legible at the final LED size instead of removing them. |
| `text_removal_method` | str | `'inpaint'` |  |  | "inpaint" gives the best reconstruction; "soft_fill" needs no extra dependency; "crop_preference" nudges the crop to avoid text instead of editing pixels. One of: inpaint, soft_fill, crop_preference. |
| `max_logo_area_percent` | float | `25.0` |  |  | A detected text region larger than this is treated as too big to be a normal logo and left alone. |
| `idle_clock` | bool | `False` |  |  | Show the time as digits, hours above minutes, while nothing is playing - instead of idle wallpapers or a black screen. |
| `idle_clock_theme` | str | `'plain'` |  |  | The digits' colors: "plain" is warm white, "neon" is pink and cyan. One of: plain, neon. |
| `idle_clock_12h` | bool | `False` |  |  | Use a 12-hour clock. |
| `pixoo16_profile` | str | `'legacy'` |  |  | How covers are redrawn as pixel art. Auto ranks nine profiles for each image. Icon follows common advice for 16×16 icons: few colours, strong contrast, no stray pixels. Legacy uses the same processing as the Pixoo64. One of: legacy, auto, classic_pixel, retro_arcade, posterize, silhouette, pop_art, minimalist, neon, game_boy, icon. |

### Outputs → Display Themes

A separate full-screen display (its own port) that layers selectable visual effects - color palette, blurred background, glow, and more - on top of the current artwork. Pick which themes to enable below.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `transition_exclude` | list | `[]` |  |  | One of: fade, slide-left, slide-right, slide-up, slide-down, zoom. |

### Outputs → Ulanzi TC001 / AWTRIX3

Sends now-playing text and graphics to a Ulanzi TC001 or other AWTRIX3 device.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `device_ip` | str | `''` | ✓ |  | The device's IP address on your network. |
| `app_name` | str | `'now_playing'` |  |  |  |
| `username` | str | `''` |  |  | Login username, if this service requires one. |
| `password` | str | `` |  | ✓ | Login password, if this service requires one. |
| `screen_off_hours` | str | `''` |  |  | Turn the display off during this daily window, e.g. 23:00-07:00. Leave both times empty to always keep it on. |
| `brightness_schedule` | list | `[]` |  |  |  |

### Outputs → Video display

Shows looping idle background video (Pexels/Pixabay) plus now-playing artwork in a browser.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `source` | str | `'pexels'` |  |  | Which stock video provider to pull idle background clips from. One of: pexels, pixabay. |
| `queries` | str | `'nature,ocean,mountains'` |  |  | Comma-separated search queries; one is picked at random per refresh. |
| `refresh_interval_seconds` | int | `3600` |  |  |  |
| `batch_size` | int | `15` |  |  |  |
| `pexels_api_key` | str | `` |  | ✓ |  |
| `pixabay_api_key` | str | `` |  | ✓ |  |
| `transition_exclude` | list | `[]` |  |  | One of: fade, slide-left, slide-right, slide-up, slide-down, zoom. |

### Outputs → Web display

A full-screen now-playing display in any browser, with image transitions.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `transition_exclude` | list | `[]` |  |  | One of: fade, slide-left, slide-right, slide-up, slide-down, zoom. |
| `idle_clock` | bool | `False` |  |  | Show a Swedish word clock full-screen while nothing is playing, instead of idle wallpapers. The clock is also always available at /ordklocka. |
| `idle_clock_style` | str | `'words'` |  |  | "words" is the word clock grid (/ordklocka); "split_flap" is an old railway departure board whose flaps rattle to each word (/ordklocka/tavla); "matrix" has falling green code rain write the words (/ordklocka/matrix); "neon" is a flickering neon sign on a brick wall (/ordklocka/neon); "fridge_magnets" slides letter magnets into place on a fridge door (/ordklocka/magneter); "bus_sign" is an orange LED bus destination sign (/ordklocka/buss); "teletext" is a Text-TV page (/ordklocka/texttv); "letter_tiles" lays the words out as wooden letter tiles on a word game board (/ordklocka/brickor); "embroidery": cross-stitch embroidery in a hoop, stitched letter by letter (/ordklocka/broderi); "counter_drums": rolling letter drums like an old mechanical counter (/ordklocka/rakneverk); "balloons": letter balloons floating in the sky (/ordklocka/ballonger); "constellations": the words as constellations in a night sky (/ordklocka/stjarnor); "typographic": huge type showing only the current words, which glide to their new places when the time changes (/ordklocka/typografi); "terminal": green or amber text typed on an old computer terminal, with optional blinking cursor and CRT effect (/ordklocka/terminal); "e_paper": black text on white or warm grey paper, like an e-book reader (/ordklocka/epapper); "art": the words drift across the screen, change size and form new patterns, like living digital art (/ordklocka/konst); "narrative": natural language, e.g. "Klockan är snart halv fyra på eftermiddagen" or "Klockan är snart femton trettio" (/ordklocka/berattande); "swiss": Swiss graphic design: big black letters on white, one accent colour, placed asymmetrically in a strict grid (/ordklocka/schweiz); "zen": a single quiet phrase in the middle of an empty screen, with slow fades (/ordklocka/zen); "brutalist": huge letters, hard contrasts and words broken over several lines (/ordklocka/brutal); "nixie": glowing orange letters inside old nixie tubes, with glass reflections (/ordklocka/nixie); "led_matrix": words made of small LED dots on a railway station timetable sign (/ordklocka/ledmatris); "waves": words float across the screen like waves; the current ones rise out of the motion (/ordklocka/vagor); "word_cloud": all time words scattered as a word cloud; the current ones grow and light up (/ordklocka/ordmoln); "poetic": short poetic lines such as "Morgonen har just passerat nio" or "Midnatten närmar sig" (/ordklocka/poetisk); "day_line": a horizontal line for the whole day with the parts of the day marked (/ordklocka/dagslinje); "calendar": a tear-off calendar with weekday, date and time in words (/ordklocka/kalender); "circadian": the background slowly shifts from warm morning tones to deep night blue, with the parts of the day (/ordklocka/dygnsrytm); "pixel": classic 8-bit style with big pixel letters that bounce into place (/ordklocka/pixel); "chalkboard": written in chalk on a blackboard, wiped and rewritten when the time changes (/ordklocka/griffeltavla); "sand": letters pressed into fine sand; an invisible rake wipes the old words and draws the new ones (/ordklocka/sand); "roller_bands": words printed on vertical bands that roll up or down and stop at the right word, like an old mechanical information sign (/ordklocka/rullband); "newspaper": an old newspaper front page whose headline is the time, with date, weekday and part of the day below (/ordklocka/tidning); "screensaver": old screensaver styles: the words bounce around, rotate in 3D or fly through a star field (/ordklocka/skarmslackare); "perspective": the letters scattered in 3D space; a virtual camera moves to the one angle where they line up and become readable (/ordklocka/perspektiv); "calligraphy": an invisible calligrapher writes the time with elegant pen strokes, in a choice of styles (/ordklocka/kalligrafi); "variable_font": a variable font whose width, weight and slant keep changing; the letters stretch and shrink when the time changes (/ordklocka/variabel); "cut_outs": words put together from letters cut out of different newspapers, each with its own font, colour and size (/ordklocka/urklipp); "mechanical_flip": a mechanical flip clock in a ridged frame (/ordklocka/mekanisk). One of: words, split_flap, matrix, neon, fridge_magnets, bus_sign, teletext, letter_tiles, embroidery, counter_drums, balloons, constellations, typographic, terminal, e_paper, art, narrative, swiss, zen, brutalist, nixie, led_matrix, waves, word_cloud, poetic, day_line, calendar, circadian, pixel, chalkboard, sand, roller_bands, newspaper, screensaver, perspective, calligraphy, variable_font, cut_outs, mechanical_flip. |
| `idle_clock_12h` | bool | `False` |  |  | Use a 12-hour clock: the afternoon reads the classic way too ("fem i halv tre" at 14:25) instead of digitally ("fjorton tjugofem"). Each clock page also has a 12 h / 24 h toggle in its panel. |
| `weather_entity` | str | `''` |  |  | No longer used: the weather word clock was removed. Kept so older configs still load; it can be left blank. |


### Content filters (every output type)

Every output listed above also accepts these fields, in addition to its own - see config.example.yaml's "Per-output content filters" section for how they interact.


| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `allow_media_types` | list | `[]` |  |  | Leave empty to show every media type. One of: music, movie, episode. |
| `deny_media_types` | list | `[]` |  |  | Leave empty to not block any media type. One of: music, movie, episode. |
| `allow_sources` | list | `[]` |  |  | Leave empty to show every source. One of: appletv, browser, chromecast, emby, foobar2000, homeassistant, jellyfin, kodi, lms, mopidy, mpd, plex, shield, sonos, spotify, vinyl, vlc, youtube. |
| `deny_sources` | list | `[]` |  |  | Leave empty to not block any source. One of: appletv, browser, chromecast, emby, foobar2000, homeassistant, jellyfin, kodi, lms, mopidy, mpd, plex, shield, sonos, spotify, vinyl, vlc, youtube. |
| `idle_when_filtered` | bool | `False` |  |  | When on, this display switches to its idle screen instead of just freezing on the last item, whenever the rules above block what's currently playing. |
| `active_hours` | str | `''` |  |  | Example: 08:00 to 22:00 keeps this display active only during the day. Leave both empty for always-on. |
| `label` | str | `''` |  |  | Optional - shown instead of "Instance #2" etc. when there's more than one of this type. |

## Artwork & metadata enrichers

### Enrichers → ai_artwork

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `7860` |  |  | The network port it listens on - the default is usually correct. |
| `steps` | int | `20` |  |  |  |
| `width` | int | `512` |  |  |  |
| `height` | int | `512` |  |  |  |
| `timeout_seconds` | int | `120` |  |  |  |

### Enrichers → Discogs

Looks up album cover art on Discogs.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `token` | str | `` | ✓ | ✓ | An access token from the service's own website or app. |

### Enrichers → Fanart.tv

Fetches high-quality movie/TV backdrops and posters.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Enrichers → Audio fingerprinting

Identifies vinyl audio via the vinyl_recognizer service's fingerprint matching.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8091` |  |  | The network port it listens on - the default is usually correct. |
| `max_age_seconds` | int | `120` |  |  |  |

### Enrichers → Last.fm

Fetches artist photos from Last.fm.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Enrichers → Local music library

Looks up cached metadata from mediainfo's own local music library, avoiding repeat external lookups.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `True` |  |  | Turn this on to start using it. |

### Enrichers → Lidarr

Adds a discography list from your Lidarr library.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8686` |  |  | The network port it listens on - the default is usually correct. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |
| `max_discography_items` | int | `50` |  |  | Cap on how many tracks to list for a prolific artist. |

### Enrichers → mediadata

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |

### Enrichers → MusicBrainz

Looks up album cover art via the free Cover Art Archive - no API key needed.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |

### Enrichers → OMDb

Adds movie/show ratings from OMDb.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Enrichers → Radarr

Confirms movie details against your Radarr library.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `7878` |  |  | The network port it listens on - the default is usually correct. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Enrichers → Sonarr

Confirms TV show/episode details against your Sonarr library.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `''` | ✓ |  | The device or server's hostname or IP address on your network. |
| `port` | int | `8989` |  |  | The network port it listens on - the default is usually correct. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |

### Enrichers → SVT Play

Resolves Swedish SVT Play titles, so other enrichers can find matching artwork.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `True` |  |  | Turn this on to start using it. |
| `sonarr_host` | str | `''` |  |  |  |
| `sonarr_port` | int | `8989` |  |  |  |
| `sonarr_api_key` | str | `` |  | ✓ |  |

### Enrichers → TheTVDB

Fetches TV show/episode artwork and details.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |
| `pin` | str | `` |  | ✓ | Only needed for "user-supported" TheTVDB API keys. |
| `max_search_candidates` | int | `5` |  |  |  |

### Enrichers → TMDB

Fetches movie/TV artwork and ratings from The Movie Database.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `api_key` | str | `` | ✓ | ✓ | A credential from the service's own website or app - see its help text below for where to get one. |
| `fetch_cast` | bool | `False` |  |  | Fetch top-billed cast (name, character, headshot) for the Cast/Crew Mosaic Display Theme. Off by default - one extra TMDb API call per new movie/TV item. |
| `cast_size` | int | `8` |  |  | Cap on how many top-billed cast members to store. |

### Enrichers → Wikipedia

Adds a short plot or artist summary from Wikipedia - no API key needed.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |


## Lyrics & text enrichers

### Text enrichers → LRCLIB

Free, public time-synced lyrics lookup - no API key needed.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |

### Text enrichers → Local Media Data Cache (lyrics)

Checks the local unified media-data cache for lyrics before falling back to LRCLIB.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |

### Text enrichers → Ollama (local AI text)

Generates text via a local Ollama instance.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `host` | str | `'localhost'` |  |  | The device or server's hostname or IP address on your network. |
| `port` | int | `11434` |  |  | The network port it listens on - the default is usually correct. |
| `model` | str | `'llama3.2'` |  |  |  |
| `timeout_seconds` | int | `30` |  |  |  |


## Display Themes

### Themes → Artist Spotlight

A portrait card with the current artist's photo and a short bio blurb.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `corner` | str | `'bottom-left'` |  |  | Where the artist card appears on screen. One of: bottom-right, bottom-left, top-right, top-left, center. |
| `size_vw` | int | `25` |  |  | Max width as a percentage of screen width. |
| `show_bio` | bool | `True` |  |  | Show a short bio snippet below the artist name. |

### Themes → Blurred Background

Fills the screen behind the artwork with a heavily blurred, darkened copy of it.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `blur_radius` | int | `40` |  |  | How heavily to blur the background - higher is softer. |
| `brightness` | float | `0.6` |  |  | 1.0 = unchanged, below 1 darkens (keeps foreground text/art readable), above 1 brightens. |

### Themes → Cast/Crew Mosaic

A grid of top-billed cast headshots for the current movie/TV item. Needs enrichers.tmdb.fetch_cast enabled.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `corner` | str | `'top-right'` |  |  | Where the cast grid appears on screen. One of: bottom-right, bottom-left, top-right, top-left, center. |
| `size_vw` | int | `30` |  |  | Max width as a percentage of screen width. |
| `max_cast` | int | `6` |  |  | Cap on how many cast members to show - further capped by enrichers.tmdb.cast_size. |

### Themes → Color Palette

Shows the current artwork's dominant colors as a strip of swatches.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `swatch_count` | int | `5` |  |  | How many color swatches to show, most-prevalent first. |
| `swatch_position` | str | `'bottom'` |  |  | Where the swatch strip appears on screen. One of: bottom, top, side. |

### Themes → Equalizer

A decorative bar/wave animation suggesting audio activity. Music only - not a real audio visualizer, since no source exposes an actual audio signal.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `style` | str | `'bars'` |  |  | "bars" shows a row of animated bars; "wave" shows a scrolling waveform ribbon. Purely decorative - not driven by real audio. One of: bars, wave. |
| `position` | str | `'bottom'` |  |  | Which screen edge the strip runs along - all four corners are already used by other themes' defaults. One of: bottom, top. |
| `bar_count` | int | `24` |  |  | Number of bars, style="bars" only. |
| `opacity` | float | `0.7` |  |  | How visible the effect is, from 0 (invisible) to 1 (fully visible). |

### Themes → Glow

A soft, slowly pulsing ambient glow behind the artwork, colored from it.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `intensity` | float | `0.6` |  |  | How visible the glow is at its peak, from 0 (invisible) to 1 (fully visible). |
| `color_source` | str | `'album_art'` |  |  | "album_art" colors the glow from the artwork's own dominant color; "fixed" always uses fixed_color below. One of: album_art, fixed. |
| `fixed_color` | str | `'#ffffff'` |  |  | A CSS color (e.g. #ff8800) used when color_source is "fixed". |
| `pulse` | bool | `True` |  |  | Slowly grow and shrink the glow on a loop, instead of staying a fixed size. |

### Themes → Ken Burns

A slow, continuous pan/zoom on the artwork - the classic documentary-style effect.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `duration_seconds` | int | `20` |  |  | Seconds for one full pan/zoom cycle - lower is more noticeable motion. |
| `opacity` | float | `0.5` |  |  | How visible the animated layer is, from 0 (invisible) to 1 (fully visible). |

### Themes → Lyrics Ticker

A karaoke-style ticker highlighting the current line of time-synced lyrics. Music only - needs synced lyrics available (e.g. via text_enrichers.lrclib).

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `position` | str | `'top'` |  |  | Which screen edge the ticker runs along. One of: bottom, top. |
| `show_next_line` | bool | `True` |  |  | Show the upcoming line, faded, below the current one. |

### Themes → Media Mosaic

A grid of related artwork (other albums, other posters/fanart) alongside the current pick.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `corner` | str | `'top-right'` |  |  | Where the mosaic appears on screen. One of: bottom-right, bottom-left, top-right, top-left, center. |
| `size_vw` | int | `30` |  |  | Max width as a percentage of screen width. |
| `max_tiles` | int | `6` |  |  | Cap on how many tiles to include - only artwork already available for the current item (other albums, posters, fanart) is used, never fetched specially. |

### Themes → Now Playing Progress

A real-data full-width playback progress border along one screen edge. Works for music, movies, and TV whenever position/duration are known.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `position` | str | `'bottom'` |  |  | Which screen edge the progress border runs along. One of: bottom, top. |
| `thickness_px` | int | `6` |  |  | Height of the border in pixels. |
| `color` | str | `'#ffffff'` |  |  | A CSS color (e.g. #ff8800) for the filled portion. |

### Themes → Timeline

A list of the artist's other albums alongside the current one. Music only - needs Lidarr configured, or just shows the current album.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `corner` | str | `'top-left'` |  |  | Where the album list appears on screen. One of: bottom-right, bottom-left, top-right, top-left, center. |
| `max_albums` | int | `8` |  |  | Cap on how many albums to list. Needs enrichers.lidarr configured with the playing artist in your Lidarr library - otherwise this just shows the current album. |

### Themes → Vinyl

Shows the album art as a spinning vinyl record. Music only.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `corner` | str | `'bottom-left'` |  |  | Where the record appears on screen. One of: bottom-right, bottom-left, top-right, top-left, center. |
| `size_vmin` | int | `40` |  |  | Diameter as a percentage of the shorter screen dimension. |
| `rotation_seconds` | int | `8` |  |  | Seconds for one full rotation - lower spins faster. Purely decorative - it can't stop on pause, since no source reports that state. |

### Themes → Word Cloud

Shows a word cloud built from the lyrics (music) or plot summary (movies/TV), colored from the artwork.

| Field | Type | Default | Required | Secret | Help |
|---|---|---|---|---|---|
| `enabled` | bool | `False` |  |  | Turn this on to start using it. |
| `corner` | str | `'bottom-right'` |  |  | Where the word cloud appears on screen. One of: bottom-right, bottom-left, top-right, top-left, center. |
| `size_vw` | int | `35` |  |  | Width as a percentage of screen width (it's square, so this sets its height too, capped to screen height). |

