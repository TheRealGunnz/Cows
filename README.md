# Cows

A Stremio addon with one 24/7 live stream of cows.
Install: `https://<your-domain>/manifest.json`

- Before the first start, set `BASE_URL` in `compose.yaml` to the public address
  your instance is reached at (it replaces the `https://cows.example.com`
  placeholder). Stremio is given links built from it, so it must be reachable
  from your devices.
- Start, or apply a change: `docker compose up -d --build`
- If the stream stops because YouTube changed something, get the newest yt-dlp:
  `docker compose build --no-cache && docker compose up -d`
- If the cam moves to a new video, set `YOUTUBE_ID` in `compose.yaml`.
- Failover: every minute the cams are checked in order: main (`YOUTUBE_ID`),
  backup (`BACKUP_YOUTUBE_ID`), third (`THIRD_YOUTUBE_ID`). `/cows.m3u8` carries
  the first one on the air, so it goes back to a higher cam as soon as that is
  live again. A cam that stops mid-stream sits out for two minutes first.
- Smooth playback: the cams upload unevenly, so `/cows.m3u8` runs about a minute
  behind live. Segments are held back and handed out at real-time pace, and that
  reserve rides out slow patches (`reserve_s` in `/health`; `RESERVE` in `cows.py`). Players already watching
  move across without stopping (the playlist marks the switch with
  `EXT-X-DISCONTINUITY`). `/health` shows which cam is on.
- `make_logo.py` draws the icon.
