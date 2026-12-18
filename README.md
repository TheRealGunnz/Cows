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
- When the main cam's broadcast (`YOUTUBE_ID`) is over, the channel's new one is
  found by itself (`YOUTUBE_CHANNEL`, and `YOUTUBE_TITLE` for words in its title).
- Failover: every minute all cams are checked: main, backup
  (`BACKUP_YOUTUBE_ID`), third (`THIRD_YOUTUBE_ID`). `/cows.m3u8` carries the
  first one on the air, so a backup only shows while every cam before it is
  down. A cam that stops mid-stream sits out for two minutes before it is used
  again, longer if it keeps happening.
- Smooth playback: the cams upload unevenly, so `/cows.m3u8` runs about a minute
  behind live. Segments are held back and handed out at real-time pace, and that
  reserve rides out slow patches (`reserve_s` in `/health`; `RESERVE` in `cows.py`). Players already watching
  move across without stopping (the playlist marks the switch with
  `EXT-X-DISCONTINUITY`). `/health` shows which cam is on.
- `make_logo.py` draws the icon.
