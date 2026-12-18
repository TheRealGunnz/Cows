import asyncio
import json
import logging
import math
import os
import re
import time
import urllib.request
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import parse_qs, urljoin

import yt_dlp
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

log = logging.getLogger("cows")
quiet = logging.getLogger("yt-dlp")
quiet.setLevel(logging.CRITICAL + 1)
YTDLP = {"quiet": True, "no_warnings": True, "logger": quiet}

BASE_URL = os.environ.get("BASE_URL", "http://localhost:61472").rstrip("/")
CAMS = [
    ("main", os.environ.get("YOUTUBE_ID", "IA6Jx1FYUbg"),
     "live from the pasture"),
    ("backup", os.environ.get("BACKUP_YOUTUBE_ID", "CvhjgMSzKWI"),
     "live from the barn"),
    ("third", os.environ.get("THIRD_YOUTUBE_ID", "dKFwk3MDu74"),
     "pasture highlights"),
]
CHANNELS = {
    "main": (os.environ.get("YOUTUBE_CHANNEL", "UCyEns5uyTc4DhJbFMhJNiXw"),
             os.environ.get("YOUTUBE_TITLE", "Rinder LIVE")),
}
CACHE = Path(os.environ.get("CACHE_FILE", "/data/sources.json"))

PROBE_EVERY = 60
RENEW_AFTER = 2 * 3600
POLL_EVERY = 2.5
STALL_AFTER = 40
SIT_OUT = 120
MAX_SIT_OUT = 900
FORGIVE_AFTER = 3600
RESERVE = 60
MAX_RESERVE = 120
START_SEGMENTS = 3
WINDOW = 8
TICK = 1.0
IDLE_AFTER = 90
UA = "Mozilla/5.0 (compatible; cows)"

ID = "cows-247"
META = {
    "id": ID,
    "type": "movie",
    "name": "24/7 Cows",
    "poster": f"{BASE_URL}/static/poster.jpg",
    "posterShape": "poster",
    "background": f"{BASE_URL}/static/poster.jpg",
    "description": "A 24/7 live cam from a cow farm. They're out there right "
                   "now. Grazing. Existing. Mooing, occasionally.",
    "genres": ["Fan Favorite"],
    "runtime": "∞",
}
MANIFEST = {
    "id": "live.infiniterra.cows",
    "version": "1.1.0",
    "name": "Cows",
    "description": "Gunnz has brought the cows back to the farm!",
    "logo": f"{BASE_URL}/static/logo.png",
    "types": ["movie"],
    "idPrefixes": [ID],
    "resources": ["catalog", "meta", "stream"],
    "catalogs": [{"type": "movie", "id": "cows", "name": "24/7 Cows",
                  "extra": [{"name": "search"}]}],
}


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=8) as response:
        return response.read().decode()


def parse(text: str, base: str):
    if not text.startswith("#EXTM3U"):
        return None
    first, segments, duration, gap, ended = 0, [], None, False, False
    for line in map(str.strip, text.splitlines()):
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            first = int(line.split(":", 1)[1])
        elif line.startswith("#EXTINF:"):
            duration = float(line[8:].split(",", 1)[0])
        elif line == "#EXT-X-DISCONTINUITY":
            gap = True
        elif line == "#EXT-X-ENDLIST":
            ended = True
        elif line and not line.startswith("#"):
            segments.append((duration or 5.0, urljoin(base, line), gap))
            duration, gap = None, False
    return first, segments, ended


def extract(video_id: str) -> dict:
    with yt_dlp.YoutubeDL(YTDLP) as ydl:
        info = ydl.extract_info(
            f"https://www.youtube.com/watch?v={video_id}", download=False)
    if info.get("live_status") != "is_live":
        raise RuntimeError("the broadcast is not live")
    muxed = [f for f in info.get("formats") or []
             if "m3u8" in (f.get("protocol") or "") and f.get("url")
             and f.get("vcodec") not in (None, "none")
             and f.get("acodec") not in (None, "none")
             and (f.get("height") or 0) <= 720]
    if not muxed:
        raise RuntimeError("no playlist with sound and picture")
    url = max(muxed, key=lambda f: f.get("height") or 0)["url"]
    parsed = parse(fetch(url), url)
    if not parsed or not parsed[1] or parsed[2]:
        raise RuntimeError("the playlist has nothing live in it")
    expires = re.search(r"/expire/(\d+)/", url)
    return {"id": video_id, "url": url, "fetched": time.time(),
            "expires": int(expires[1]) if expires else time.time() + 4 * 3600}


def find_broadcast(channel: str, title: str, not_this: str) -> str | None:
    with yt_dlp.YoutubeDL({**YTDLP, "extract_flat": True, "playlistend": 30}) as ydl:
        info = ydl.extract_info(
            f"https://www.youtube.com/channel/{channel}/streams", download=False)
    return next((e["id"] for e in (info or {}).get("entries") or []
                 if e.get("live_status") == "is_live" and e["id"] != not_this
                 and title.lower() in (e.get("title") or "").lower()), None)


class Cam:
    def __init__(self, role: str, video_id: str, where: str, saved: dict):
        self.role, self.where = role, where
        self.configured_id = video_id
        self.data: dict | None = saved.get(video_id)
        self.video_id = (self.data or {}).get("id", video_id)
        self.live = self.data is not None
        self.checked = 0.0
        self.why = ""
        self.newest: tuple[str, int] | None = None
        self.moved = 0.0
        self.failures: list[float] = []
        self.sitting_out_until = 0.0

    def sitting_out(self) -> bool:
        return time.time() < self.sitting_out_until

    def usable(self) -> bool:
        return (self.live and bool(self.data)
                and self.data["expires"] > time.time() + 300)

    def stale(self) -> bool:
        return not self.data or time.time() - self.data["fetched"] > RENEW_AFTER

    def saw(self, number: int) -> None:
        if self.newest != (self.video_id, number):
            self.newest = (self.video_id, number)
            self.moved = time.time()

    def frozen(self) -> bool:
        return time.time() - self.moved > STALL_AFTER

    async def peek(self) -> bool:
        if not self.data:
            return False
        url = self.data["url"]
        try:
            parsed = parse(await asyncio.to_thread(fetch, url), url)
        except Exception:
            return False
        if not parsed or parsed[2] or not parsed[1]:
            return False
        self.saw(parsed[0] + len(parsed[1]) - 1)
        return True

    async def look_up(self, video_id: str) -> None:
        data = await asyncio.to_thread(extract, video_id)
        if video_id != self.video_id:
            log.info("%s cam has moved to a new broadcast: %s", self.role, video_id)
        self.data, self.video_id = data, video_id
        cams.save()

    async def look_for_new_broadcast(self) -> bool:
        channel, title = CHANNELS.get(self.role, ("", ""))
        if not channel:
            return False
        try:
            found = await asyncio.to_thread(
                find_broadcast, channel, title, self.video_id)
            if not found:
                return False
            await self.look_up(found)
        except Exception as error:
            log.warning("%s cam: no new broadcast found: %s", self.role, error)
            return False
        return await self.peek()

    async def check(self) -> str:
        why = "the playlist has nothing live in it"
        good = not self.stale() and await self.peek()
        if not good:
            async with cams.looking_up:
                try:
                    await self.look_up(self.video_id)
                except Exception as error:
                    why = str(error)
                good = await self.peek()
        if good and self.frozen():
            good, why = False, "no new video"
        if not good:
            async with cams.looking_up:
                good = await self.look_for_new_broadcast()
        return "" if good else why

    async def probe(self) -> None:
        why = await self.check()
        self.checked = time.time()
        if why and (self.live or not self.why):
            log.warning("%s cam (%s) is off the air: %s",
                        self.role, self.video_id, why)
        elif not why and not self.live:
            log.info("%s cam (%s) is on the air", self.role, self.video_id)
        self.live, self.why = not why, why

    def failed(self, why: str) -> None:
        now = time.time()
        log.warning("%s cam (%s) stopped: %s", self.role, self.video_id, why)
        self.live, self.why = False, why
        self.failures = [t for t in self.failures if now - t < FORGIVE_AFTER] + [now]
        self.sitting_out_until = now + min(
            SIT_OUT * 2 ** (len(self.failures) - 1), MAX_SIT_OUT)
        cams.wake.set()


class Cams:

    def __init__(self):
        saved = {}
        with suppress(OSError, ValueError):
            saved = json.loads(CACHE.read_text())
        if not isinstance(saved, dict):
            saved = {}
        self.all = [Cam(role, video_id, where, saved)
                    for role, video_id, where in CAMS if video_id]
        self.wake = asyncio.Event()
        self.probing = asyncio.Lock()
        self.looking_up = asyncio.Lock()

    def active(self) -> Cam | None:
        usable = [cam for cam in self.all if cam.usable()]
        return next((cam for cam in usable if not cam.sitting_out()),
                    usable[0] if usable else None)

    def save(self) -> None:
        data = {c.configured_id: c.data for c in self.all if c.data}
        with suppress(OSError):
            CACHE.write_text(json.dumps(data))

    async def probe(self) -> None:
        async with self.probing:
            await asyncio.gather(*(cam.probe() for cam in self.all))

    async def keep_watch(self) -> None:
        while True:
            self.wake.clear()
            try:
                await self.probe()
            except Exception:
                log.exception("the probe failed")
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.wake.wait(), PROBE_EVERY)


def older(numbered: list, seconds: float) -> list:
    _, duration, url, _ = numbered[0]
    found = re.search(r"/sq/(\d+)/", url)
    if not found or seconds <= 0:
        return []
    first = int(found[1])
    return [(None, duration, url.replace(f"/sq/{first}/", f"/sq/{first - k}/"), False)
            for k in range(int(seconds // duration), 0, -1)]


class Feed:

    def __init__(self):
        self.segments: deque = deque()
        self.held: deque = deque()
        self.release_at = 0.0
        self.next_seq = int(time.time())
        self.gaps = 0
        self.target = 5
        self.source: tuple[str, int] | None = None
        self.last_new = 0.0
        self.read_at = 0.0
        self.asked = 0.0
        self.lock = asyncio.Lock()
        self.task: asyncio.Task | None = None

    def reserve(self) -> float:
        return sum(d for d, _, _ in self.held)

    def add(self, duration: float, url: str, gap: bool) -> None:
        self.segments.append({"seq": self.next_seq, "duration": duration,
                              "url": url, "gap": gap})
        self.next_seq += 1
        self.target = max(self.target, math.ceil(duration))
        while len(self.segments) > WINDOW:
            if self.segments.popleft()["gap"]:
                self.gaps += 1

    def release(self) -> None:
        now = time.time()
        if not self.segments:
            for _ in range(min(START_SEGMENTS, len(self.held))):
                self.add(*self.held.popleft())
            if self.segments:
                self.release_at = now + self.segments[-1]["duration"]
            return
        while self.held and (now >= self.release_at or self.reserve() > MAX_RESERVE):
            segment = self.held.popleft()
            self.add(*segment)
            self.release_at = max(self.release_at, now - 30) + segment[0]

    async def poll(self) -> None:
        async with self.lock:
            self.read_at = time.time()
            for _ in cams.all:
                if not cams.active():
                    await cams.probe()
                cam = cams.active()
                if not cam or await self._read(cam):
                    break
            self.release()

    async def _read(self, cam: Cam) -> bool:
        url = cam.data["url"]
        try:
            parsed = parse(await asyncio.to_thread(fetch, url), url)
        except Exception as error:
            parsed, why = None, str(error)
        else:
            why = "the playlist ended" if parsed and parsed[2] else "bad playlist"
        if not parsed or parsed[2] or not parsed[1]:
            cam.failed(why)
            return False
        first, upstream, _ = parsed
        numbered = [(first + i, *s) for i, s in enumerate(upstream)]
        last = numbered[-1][0]

        cam.saw(last)

        if self.source and self.source[0] == cam.video_id and last >= self.source[1] - 10:
            fresh = [s for s in numbered if s[0] > self.source[1]]
            if not fresh:
                if time.time() - self.last_new > STALL_AFTER:
                    cam.failed(f"no new video for {STALL_AFTER} s")
                    return False
                return True
            switching = False
        else:
            switching = bool(self.segments)
            if switching:
                log.info("playlist now follows the %s cam", cam.role)
            self.held.clear()
            want = RESERVE + (0 if switching else START_SEGMENTS * numbered[0][1])
            fresh = older(numbered, want - sum(s[1] for s in numbered)) + numbered

        for i, (_seq, duration, segment, gap) in enumerate(fresh):
            self.held.append((duration, segment, gap or (switching and i == 0)))
        self.source = (cam.video_id, last)
        self.last_new = time.time()
        return True

    async def follow(self) -> None:
        try:
            while time.time() - self.asked < IDLE_AFTER:
                if time.time() - self.read_at >= POLL_EVERY:
                    await self.poll()
                self.release()
                await asyncio.sleep(TICK)
        finally:
            self.segments.clear()
            self.held.clear()
            self.source = None
            self.task = None

    async def playlist(self) -> str | None:
        self.asked = time.time()
        if not self.segments:
            await self.poll()
        if not self.task:
            self.task = asyncio.create_task(self.follow())
        if not self.segments:
            return None
        lines = ["#EXTM3U", "#EXT-X-VERSION:3",
                 f"#EXT-X-TARGETDURATION:{self.target}",
                 f"#EXT-X-MEDIA-SEQUENCE:{self.segments[0]['seq']}",
                 f"#EXT-X-DISCONTINUITY-SEQUENCE:{self.gaps}"]
        for s in self.segments:
            if s["gap"]:
                lines.append("#EXT-X-DISCONTINUITY")
            lines += [f"#EXTINF:{s['duration']:.3f},", s["url"]]
        return "\n".join(lines) + "\n"


cams: Cams
feed: Feed


async def manifest(_request):
    return JSONResponse(MANIFEST)


async def catalog(request):
    extra = parse_qs(request.path_params.get("extra", ""))
    search = extra.get("search", [""])[0].lower()
    found = not search or "cow" in search or search in META["name"].lower()
    return JSONResponse({"metas": [META] if found else []})


async def meta(_request):
    return JSONResponse({"meta": META})


async def stream(_request):
    cam = cams.active()
    if not cam:
        return JSONResponse({"streams": []})
    return JSONResponse({"streams": [{
        "name": "Cows 🐄",
        "description": f"24/7 Cows — {cam.where}\n720p",
        "url": f"{BASE_URL}/cows.m3u8",
    }]})


async def cows(_request):
    text = await feed.playlist()
    if not text:
        return Response("The cows are away. Try again soon.", 503,
                        {"Retry-After": "30"})
    return Response(text, media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": "no-store"})


async def health(_request):
    cam = cams.active()
    return JSONResponse({
        "ok": True,
        "live": cam is not None,
        "active": cam.role if cam else None,
        "cams": {c.role: c.live if time.time() - c.checked < 5 * PROBE_EVERY
                 else None for c in cams.all},
        "watching": feed.task is not None,
        "reserve_s": round(feed.reserve(), 1),
    })


async def home(_request):
    install = re.sub(r"^https?://", "stremio://", BASE_URL) + "/manifest.json"
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cows</title><link rel="icon" href="/static/logo.png">
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;text-align:center;
font:18px/1.5 system-ui,sans-serif;background:#eaf6df;color:#2b2320}}
main{{padding:24px}} img{{width:176px;height:176px}} h1{{margin:12px 0 0;font-size:40px}}
a{{display:inline-block;margin:12px 0;padding:12px 28px;border-radius:12px;
background:#2b2320;color:#fff;text-decoration:none;font-weight:600}}
code{{font-size:14px;overflow-wrap:anywhere}}
</style></head><body><main>
<img src="/static/logo.png" alt="">
<h1>{MANIFEST["name"]}</h1><p>{MANIFEST["description"]}</p>
<a href="{install}">Install in Stremio</a>
<p>Or paste this into Stremio's addon search:<br><code>{BASE_URL}/manifest.json</code></p>
</main></body></html>""")


@asynccontextmanager
async def lifespan(_app):
    global cams, feed
    cams, feed = Cams(), Feed()
    task = asyncio.create_task(cams.keep_watch())
    yield
    task.cancel()
    if feed.task:
        feed.task.cancel()


app = Starlette(
    lifespan=lifespan,
    middleware=[Middleware(CORSMiddleware, allow_origins=["*"],
                           allow_headers=["*"])],
    routes=[
        Route("/", home),
        Route("/health", health),
        Route("/manifest.json", manifest),
        Route("/catalog/movie/cows.json", catalog),
        Route("/catalog/movie/cows/{extra}.json", catalog),
        Route(f"/meta/movie/{ID}.json", meta),
        Route(f"/stream/movie/{ID}.json", stream),
        Route("/cows.m3u8", cows),
        Mount("/static", StaticFiles(directory=Path(__file__).parent / "static")),
    ],
)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
