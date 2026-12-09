import os
import sys
import re
import json
import time
import asyncio
from typing import Optional, Dict, Any, List
from urllib.parse import urlparse, quote, unquote

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from curl_cffi.requests import get as curl_get, post as curl_post

# Optional Playwright for modern Douyin anti-scraping bypass
try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False


class DouyinBrowserPool:
    """Persistent headless Edge browser pool to bypass Douyin anti-scraping in background."""
    def __init__(self):
        self.playwright = None
        self.browser = None
        self.context = None
        self.warm_page = None
        self._lock = asyncio.Lock()
        self._extract_lock = asyncio.Lock()

    async def get_context(self):
        if not PLAYWRIGHT_AVAILABLE:
            return None
        async with self._lock:
            if not self.browser or not self.browser.is_connected():
                try:
                    self.playwright = await async_playwright().start()
                    launch_args = ["--disable-blink-features=AutomationControlled"]
                    if sys.platform != "win32":
                        # Ultra-low-RAM flags for free Linux Docker containers (Render 512MB / Koyeb / VPS)
                        launch_args += [
                            "--no-sandbox",
                            "--disable-setuid-sandbox",
                            "--disable-dev-shm-usage",
                            "--disable-gpu",
                            "--disable-extensions",
                            "--disable-background-networking",
                            "--disable-default-apps",
                            "--disable-sync",
                            "--mute-audio",
                            "--no-first-run",
                            "--js-flags=--max-old-space-size=128",
                        ]
                        self.browser = await self.playwright.chromium.launch(
                            headless=True, args=launch_args
                        )
                    else:
                        # Prefer installed Edge on Windows, fallback to bundled Chromium
                        try:
                            self.browser = await self.playwright.chromium.launch(
                                channel="msedge", headless=True, args=launch_args
                            )
                        except Exception:
                            self.browser = await self.playwright.chromium.launch(
                                headless=True, args=launch_args
                            )

                    self.context = await self.browser.new_context(
                        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Edg/122.0.0.0",
                        viewport={"width": 1280, "height": 800}
                    )
                    await self.context.add_init_script(
                        "delete Object.getPrototypeOf(navigator).webdriver;"
                    )
                    # Block heavy media/images/fonts/stylesheets to cut RAM by ~65% and speed up warmup
                    await self.context.route(
                        "**/*",
                        lambda route: route.abort()
                        if route.request.resource_type in ("image", "media", "font", "stylesheet")
                        else route.continue_(),
                    )
                    self.warm_page = None
                except Exception as e:
                    print(f"[DouyinBrowserPool Launch Error] {e}")
                    return None
            return self.context

    async def ensure_warm_page(self, seed_item_id: str = "6961737553342991651", post_type: str = "video"):
        """Ensure a warm Douyin page with initialized bdms/secsdk XHR interceptors is ready."""
        context = await self.get_context()
        if not context:
            return None, None
        async with self._lock:
            if self.warm_page and not self.warm_page.is_closed():
                return self.warm_page, None
            page = None
            try:
                page = await context.new_page()
                captured = []
                got_event = asyncio.Event()

                async def handle_resp(r):
                    if "/aweme/v1/web/aweme/detail/" in r.url and r.status == 200:
                        try:
                            j = await r.json()
                            if j and isinstance(j, dict) and j.get("aweme_detail"):
                                captured.append(j["aweme_detail"])
                                got_event.set()
                        except Exception:
                            pass

                page.on("response", lambda r: asyncio.create_task(handle_resp(r)))
                route_type = "note" if post_type in ("note", "slides") else "video"
                await page.goto(
                    f"https://www.douyin.com/{route_type}/{seed_item_id}",
                    wait_until="domcontentloaded",
                    timeout=25000
                )
                # Wait up to 10s for initial detail API response to fire cleanly
                try:
                    await asyncio.wait_for(got_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass
                self.warm_page = page
                page = None
                return self.warm_page, (captured[0] if captured else None)
            except Exception as e:
                print(f"[DouyinBrowserPool Warmup Error] {e}")
                if page:
                    try:
                        await page.close()
                    except Exception:
                        pass
                return None, None

    async def extract_item(self, item_id: str, post_type: str = "video") -> Optional[Dict[str, Any]]:
        async with self._extract_lock:
            return await self._extract_item_locked(item_id, post_type)

    async def _extract_item_locked(self, item_id: str, post_type: str = "video") -> Optional[Dict[str, Any]]:
        # 1. Ensure warm page (if cold start, warmup directly loads item_id and captures it!)
        warm_page, seed_detail = await self.ensure_warm_page(item_id, post_type)
        if seed_detail and str(seed_detail.get("aweme_id")) == str(item_id):
            return seed_detail

        # 2. Fast path: XHR inside warm page (~0.3s - 0.5s, auto-signed by Douyin bdms + secsdk)
        if warm_page and not warm_page.is_closed():
            try:
                xhr_res = await warm_page.evaluate(
                    """(itemId) => new Promise((resolve) => {
                        const xhr = new XMLHttpRequest();
                        const url = 'https://www.douyin.com/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&channel=channel_pc_web&aweme_id=' + itemId + '&update_version_code=170400&pc_client_type=1&support_h265=1&support_dash=0&version_code=190500&version_name=19.5.0&cookie_enabled=true&platform=PC';
                        xhr.open('GET', url, true);
                        xhr.withCredentials = true;
                        xhr.timeout = 6000;
                        xhr.onload = () => {
                            try { resolve({status: xhr.status, data: JSON.parse(xhr.responseText)}); }
                            catch (e) { resolve({status: xhr.status, data: null}); }
                        };
                        xhr.onerror = () => resolve({status: 0, data: null});
                        xhr.ontimeout = () => resolve({status: 0, data: null});
                        xhr.send();
                    })""",
                    item_id
                )
                if (
                    xhr_res
                    and isinstance(xhr_res, dict)
                    and xhr_res.get("status") == 200
                    and isinstance(xhr_res.get("data"), dict)
                    and xhr_res["data"].get("aweme_detail")
                ):
                    return xhr_res["data"]["aweme_detail"]
                print(f"[DouyinBrowserPool Warm XHR Miss] status={xhr_res.get('status') if isinstance(xhr_res, dict) else None}")
            except Exception as e:
                print(f"[DouyinBrowserPool Warm XHR Error] {e}")
                async with self._lock:
                    try:
                        await warm_page.close()
                    except Exception:
                        pass
                    self.warm_page = None

        # 3. Single-tab Fallback (critical for 512MB RAM / 0.25 vCPU Cloud containers!):
        # Reuse or replace warm_page so we NEVER have 2 Douyin Chromium tabs open simultaneously.
        async with self._lock:
            if self.warm_page and not self.warm_page.is_closed():
                try:
                    await self.warm_page.close()
                except Exception:
                    pass
                self.warm_page = None

        context = await self.get_context()
        if not context:
            return None

        page = None
        try:
            page = await context.new_page()
            captured = []
            got_event = asyncio.Event()

            async def handle_resp(r):
                if "/aweme/v1/web/aweme/detail/" in r.url and r.status == 200:
                    try:
                        j = await r.json()
                        if j and isinstance(j, dict) and j.get("aweme_detail"):
                            captured.append(j["aweme_detail"])
                            got_event.set()
                    except Exception:
                        pass

            page.on("response", lambda r: asyncio.create_task(handle_resp(r)))
            route_type = "note" if post_type in ("note", "slides") else "video"
            url = f"https://www.douyin.com/{route_type}/{item_id}"
            await page.goto(url, wait_until="domcontentloaded", timeout=25000)

            try:
                await asyncio.wait_for(got_event.wait(), timeout=12.0)
            except asyncio.TimeoutError:
                pass

            # Keep this fresh page as the single warm_page for subsequent fast XHR calls
            self.warm_page = page
            page = None
            if captured:
                return captured[0]
            return None
        except Exception as e:
            print(f"[DouyinBrowserPool Extract Error] {e}")
            # Reset browser if Chromium crashed/OOM on low-RAM container
            await self.close()
            return None
        finally:
            if page:
                try:
                    await page.close()
                except Exception:
                    pass

    async def close(self):
        async with self._lock:
            if self.warm_page:
                try:
                    await self.warm_page.close()
                except Exception:
                    pass
                self.warm_page = None
            if self.browser:
                try:
                    await self.browser.close()
                except Exception:
                    pass
                self.browser = None
            if self.playwright:
                try:
                    await self.playwright.stop()
                except Exception:
                    pass
                self.playwright = None


class FastMediaExtractor:
    def __init__(self):
        self.cache: Dict[str, Dict[str, Any]] = {}
        self.max_cache_size = 200
        self.douyin_pool = DouyinBrowserPool()

    @staticmethod
    def extract_url_from_text(text: str) -> Optional[str]:
        if not text:
            return None
        text = text.strip()

        # 1. Standard http(s) URL using strict ASCII URL characters so attached Chinese text
        #    (e.g. "https://v.douyin.com/iY3xAbCd/复制此链接...") is NEVER merged into the URL.
        m = re.search(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'*+,;=%-]+", text)
        if m:
            clean = m.group(0).rstrip(".,!?;:\"'()[]<>}")
            return clean

        # 2. Short link without protocol (e.g. v.douyin.com/xxx or vt.tiktok.com/xxx)
        m2 = re.search(
            r"(?:v\.douyin\.com|m\.douyin\.com|www\.douyin\.com|www\.iesdouyin\.com|vt\.tiktok\.com|vm\.tiktok\.com|www\.tiktok\.com)/[A-Za-z0-9._~:/?#\[\]@!$&'*+,;=%-]+",
            text,
        )
        if m2:
            return "https://" + m2.group(0).rstrip(".,!?;:\"'()[]<>}")

        # 3. Direct 15 to 21 digit Douyin / TikTok video ID
        m3 = re.search(r'\b(\d{15,21})\b', text)
        if m3:
            return f"https://www.douyin.com/video/{m3.group(1)}"

        return None

    @staticmethod
    def detect_platform(url: str) -> str:
        domain = urlparse(url).netloc.lower()
        if "douyin.com" in domain or "iesdouyin.com" in domain:
            return "douyin"
        if "tiktok.com" in domain:
            return "tiktok"
        return "douyin" if "douyin" in url.lower() else "tiktok"

    def get_real_url_fast(self, short_url: str) -> str:
        """Resolve short URL redirects (e.g. v.douyin.com or vt.tiktok.com) via fast header hops without downloading full HTML."""
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
        }
        current = short_url
        # Fast header-only redirect hop (avoids downloading heavy HTML across regions/firewalls)
        for _ in range(4):
            try:
                resp = curl_get(current, headers=headers, impersonate="chrome120", allow_redirects=False, timeout=8.0)
                loc = resp.headers.get("location") or resp.headers.get("Location")
                if loc:
                    if loc.startswith("/"):
                        parsed = urlparse(current)
                        loc = f"{parsed.scheme}://{parsed.netloc}{loc}"
                    current = loc
                    if re.search(r'(?:/(?:video|note|slides)/|(?:modal_id|aweme_id|item_ids)=)(\d{15,21})', current):
                        return current
                else:
                    break
            except Exception:
                break

        if current != short_url:
            return current

        # Fallback: standard redirect follow
        try:
            resp = curl_get(short_url, headers=headers, impersonate="chrome120", allow_redirects=True, timeout=10.0)
            return resp.url or short_url
        except Exception:
            return short_url

    # ==================== DOUYIN EXTRACTORS ====================

    @staticmethod
    def _select_best_douyin_image_url(img: Dict[str, Any]) -> str:
        """Select highest-resolution, least-compressed image URL (prefer JPEG/PNG over WebP)."""
        origin_urls = (img.get("origin_url") or {}).get("url_list") or []
        display_urls = (img.get("display_image") or {}).get("url_list") or []
        std_urls = img.get("url_list") or []
        dl_urls = img.get("download_url_list") or []

        candidates = origin_urls + std_urls + display_urls + dl_urls
        if not candidates:
            return ""

        # Prefer non-webp URLs (usually the last item in Douyin's url_list is full-res .jpeg)
        non_webp = [u for u in reversed(candidates) if u and ".webp" not in u.lower()]
        if non_webp:
            return non_webp[0]
        return candidates[-1]

    @staticmethod
    def _probe_douyin_original_quality(uri: str, min_size: int = 0) -> tuple[str, int]:
        """
        Probe Douyin's uncompressed original master stream (`ratio=default`).
        Returns (resolved_cdn_url, file_size_bytes) if larger than or equal to min_size.
        """
        if not uri:
            return "", 0
        orig_endpoint = f"https://www.douyin.com/aweme/v1/play/?video_id={uri}&ratio=default"
        headers = {
            "Range": "bytes=0-0",
            "Referer": "https://www.douyin.com/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        }
        try:
            resp = curl_get(
                orig_endpoint,
                headers=headers,
                impersonate="chrome120",
                allow_redirects=True,
                timeout=4.0,
            )
            if resp.status_code in (200, 206) and resp.url:
                content_range = resp.headers.get("Content-Range") or resp.headers.get("content-range") or ""
                size = 0
                if "/" in content_range:
                    try:
                        size = int(content_range.rsplit("/", 1)[-1])
                    except ValueError:
                        size = 0
                if size >= min_size and size > 0:
                    return resp.url, size
        except Exception:
            pass
        return "", 0

    def _select_best_douyin_video(self, video_raw: Dict[str, Any], check_original: bool = True) -> Optional[Dict[str, Any]]:
        """
        Select the highest-quality video stream from Douyin video object:
        1. Filter out low-quality segmented DASH streams.
        2. Sort `bit_rate` array by actual stream resolution, FPS, bitrate, and data_size.
        3. Probe original uncompressed master stream (`ratio=default`) and prefer it when larger.
        """
        if not video_raw or not isinstance(video_raw, dict):
            return None

        bit_rates = video_raw.get("bit_rate") or []
        parsed_streams = []
        best_h264_url = ""
        best_h264_score = (-1, -1, -1, -1)

        for br in bit_rates:
            if not isinstance(br, dict):
                continue
            if str(br.get("format") or "").lower() == "dash":
                continue
            pa = br.get("play_addr")
            if not isinstance(pa, dict):
                continue
            u_list = pa.get("url_list") or []
            if not u_list:
                continue
            # Prefer direct CDN URL (u_list[0], e.g. v3-web.douyinvod.com) over redirect endpoint
            direct_candidates = [u for u in u_list if "aweme/v1/play" not in u]
            chosen_raw = direct_candidates[0] if direct_candidates else u_list[0]
            stream_url = chosen_raw.replace("playwm", "play")
            fps = int(br.get("FPS") or 0)
            kbps = int(br.get("bit_rate") or 0)
            d_size = int(pa.get("data_size") or 0)
            gear_name = str(br.get("gear_name") or "")

            # Determine accurate stream resolution without falsely inheriting 1080p on 540p/720p gears
            h = int(pa.get("height") or 0)
            w = int(pa.get("width") or 0)
            if not h or not w:
                g_low = gear_name.lower()
                if "2160" in g_low or "4k" in g_low:
                    h, w = 2160, 3840
                elif "1440" in g_low or "2k" in g_low:
                    h, w = 1440, 2560
                elif "1080" in g_low:
                    h, w = 1080, 1920
                elif "720" in g_low:
                    h, w = 720, 1280
                elif "540" in g_low:
                    h, w = 540, 960
                else:
                    h = int(video_raw.get("height") or 0)
                    w = int(video_raw.get("width") or 0)

            is_bytevc1 = int(br.get("is_bytevc1") or br.get("is_h265") or 0)
            uri = pa.get("uri") or ""

            # Prioritize true resolution (2K/4K/1080p), FPS, bitrate, and data_size
            compat_flag = 1 if is_bytevc1 == 0 else 0
            score = (max(h, w), min(h, w), fps, kbps, d_size, compat_flag)
            parsed_streams.append({
                "score": score,
                "url": stream_url,
                "fps": fps,
                "bit_rate": kbps,
                "data_size": d_size,
                "height": h,
                "width": w,
                "uri": uri,
                "gear_name": gear_name,
                "is_bytevc1": is_bytevc1,
            })

            h264_score = (max(h, w), min(h, w), fps, kbps, d_size)
            if is_bytevc1 == 0 and h264_score > best_h264_score:
                best_h264_score = h264_score
                best_h264_url = stream_url

        best_url = ""
        best_size = 0
        best_fps = 0
        best_bitrate = 0
        width = int(video_raw.get("width") or 0)
        height = int(video_raw.get("height") or 0)
        play_addr = video_raw.get("play_addr") if isinstance(video_raw.get("play_addr"), dict) else {}
        uri = play_addr.get("uri") or video_raw.get("uri") or ""
        quality_label = "HD"

        if parsed_streams:
            parsed_streams.sort(key=lambda x: x["score"])
            top = parsed_streams[-1]
            best_url = top["url"]
            best_size = top["data_size"]
            best_fps = top["fps"]
            best_bitrate = top["bit_rate"]
            width = top["width"] or width
            height = top["height"] or height
            if not uri:
                uri = top["uri"]

        if not best_url:
            for k in ["play_addr_h264", "play_addr", "play_addr_265", "download_addr"]:
                addr = video_raw.get(k)
                if isinstance(addr, dict) and addr.get("url_list"):
                    u_list = addr["url_list"]
                    direct_candidates = [u for u in u_list if "aweme/v1/play" not in u]
                    chosen_raw = direct_candidates[0] if direct_candidates else u_list[0]
                    best_url = chosen_raw.replace("playwm", "play")
                    best_size = int(addr.get("data_size") or best_size)
                    width = int(addr.get("width") or width)
                    height = int(addr.get("height") or height)
                    if not uri:
                        uri = addr.get("uri") or ""
                    break

        if not best_url and uri:
            best_url = f"https://www.douyin.com/aweme/v1/play/?video_id={uri}&ratio=1080p&line=0"

        max_dim = max(width, height)
        min_dim = min(width, height)
        if max_dim >= 3840 or min_dim >= 2160:
            quality_label = "4K Ultra HD"
        elif max_dim >= 2560 or min_dim >= 1440:
            quality_label = "2K QHD"
        elif max_dim >= 1920 or min_dim >= 1080:
            quality_label = "1080p Full HD"
        elif max_dim >= 1280 or min_dim >= 720:
            quality_label = "720p HD"

        # Probe Douyin Original Uncompressed Master stream (`ratio=default`)
        # If available and larger than compressed bit_rate streams (and <= 120MB), use it as primary!
        raw_master_url = ""
        raw_master_size = 0
        if check_original and uri:
            orig_url, orig_size = self._probe_douyin_original_quality(uri, min_size=best_size + 65536)
            if orig_url:
                raw_master_url = orig_url
                raw_master_size = orig_size
                if orig_size <= 120 * 1024 * 1024:
                    best_url = orig_url
                    best_size = orig_size
                    quality_label = f"Original Master ({quality_label})"

        if not best_url:
            return None

        cover_urls = (
            (video_raw.get("origin_cover") or {}).get("url_list")
            or (video_raw.get("cover") or {}).get("url_list")
            or []
        )

        return {
            "url": best_url,
            "preview_url": best_h264_url or best_url,
            "raw_master_url": raw_master_url,
            "raw_master_size": raw_master_size,
            "cover": cover_urls[0] if cover_urls else "",
            "duration": video_raw.get("duration", 0) // 1000 if video_raw.get("duration") else 0,
            "width": width,
            "height": height,
            "fps": best_fps,
            "bit_rate": best_bitrate,
            "data_size": best_size,
            "quality_label": quality_label,
        }

    def _parse_douyin_struct(self, item: Dict[str, Any], item_id: str) -> Dict[str, Any]:
        desc = item.get("desc") or item.get("title") or f"douyin_{item_id}"
        author = item.get("author", {}) or {}
        avatar_list = (author.get("avatar_larger", {}).get("url_list")
                       or author.get("avatar_thumb", {}).get("url_list", [""])
                       if isinstance(author.get("avatar_thumb"), dict) else [])
        author_data = {
            "nickname": author.get("nickname", "Douyin Creator"),
            "avatar": avatar_list[0] if avatar_list else "",
            "uid": author.get("sec_uid") or author.get("uid", ""),
            "unique_id": author.get("unique_id") or author.get("short_id", "")
        }

        # Images & Live Photo (check both root 'images' and modern 'image_post_info.images')
        images_raw = (
            item.get("images")
            or item.get("image_post_info", {}).get("images")
            or item.get("image_list")
            or []
        )
        images_list = []
        has_live_photo = False

        for idx, img in enumerate(images_raw):
            main_img_url = self._select_best_douyin_image_url(img)

            live_clip_url = ""
            is_live = False

            # 1. Check video block attached to image (standard Douyin Live Photo)
            img_video = img.get("video")
            if img_video and isinstance(img_video, dict):
                best_live_vid = self._select_best_douyin_video(img_video, check_original=True)
                if best_live_vid and best_live_vid.get("url"):
                    live_clip_url = best_live_vid["url"]
                    is_live = True
                    has_live_photo = True

            # 2. Check video_play_addr directly on img
            if not live_clip_url and isinstance(img.get("video_play_addr"), dict):
                vpa_urls = img["video_play_addr"].get("url_list") or []
                if vpa_urls:
                    live_clip_url = vpa_urls[-1].replace("playwm", "play")
                    is_live = True
                    has_live_photo = True

            # 3. Check live_photo block on img
            if not live_clip_url and isinstance(img.get("live_photo"), dict):
                lp = img["live_photo"]
                lp_urls = lp.get("url_list") or []
                if not lp_urls and isinstance(lp.get("video"), dict):
                    best_lp_vid = self._select_best_douyin_video(lp["video"], check_original=True)
                    if best_lp_vid and best_lp_vid.get("url"):
                        lp_urls = [best_lp_vid["url"]]
                if lp_urls:
                    live_clip_url = lp_urls[-1]
                    is_live = True
                    has_live_photo = True

            # 4. Check clip block on img
            if not live_clip_url and isinstance(img.get("clip"), dict):
                clip_urls = img["clip"].get("url_list") or []
                if clip_urls:
                    live_clip_url = clip_urls[-1]
                    is_live = True
                    has_live_photo = True

            # 5. Check live photo indicator flags
            if img.get("live_photo_type") or img.get("image_type") == 2:
                is_live = True
                has_live_photo = True

            images_list.append({
                "index": idx + 1,
                "image_url": main_img_url,
                "is_live_photo": is_live,
                "live_video_url": live_clip_url,
                "width": img.get("width", 0),
                "height": img.get("height", 0)
            })

        # Video check (with Original Master quality & highest bit_rate selection)
        video_raw = item.get("video", {})
        video_data = self._select_best_douyin_video(video_raw, check_original=True) if isinstance(video_raw, dict) else None

        # Music check
        music_raw = item.get("music", {}) or {}
        music_url = ""
        if isinstance(music_raw, dict):
            m_play = music_raw.get("play_url", {})
            m_urls = m_play.get("url_list", []) if isinstance(m_play, dict) else []
            music_url = m_urls[0] if m_urls else ""

        music_data = {
            "title": music_raw.get("title", ""),
            "author": music_raw.get("author", ""),
            "url": music_url,
            "cover": music_raw.get("cover_large", {}).get("url_list", [""])[0] if isinstance(music_raw.get("cover_large"), dict) else ""
        }

        # Statistics
        stats_raw = item.get("stats", {}) or item.get("statistics", {}) or {}
        stats = {
            "likes": stats_raw.get("digg_count", 0),
            "comments": stats_raw.get("comment_count", 0),
            "shares": stats_raw.get("share_count", 0),
            "collects": stats_raw.get("collect_count", 0)
        }

        media_type = "live_photo" if has_live_photo else ("image" if images_list else "video")

        return {
            "platform": "douyin",
            "id": str(item_id),
            "title": desc,
            "author": author_data,
            "media_type": media_type,
            "has_live_photo": has_live_photo,
            "video": video_data,
            "images": images_list,
            "music": music_data,
            "statistics": stats
        }

    def extract_douyin_from_router_fast(self, item_id: str, post_type: str = "video") -> Optional[Dict[str, Any]]:
        """Attempt fast SSR router extraction from iesdouyin share endpoints."""
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1",
            "Referer": "https://www.douyin.com/"
        }
        alt_type = "note" if post_type == "video" else "video"
        endpoints = [
            f"https://www.iesdouyin.com/share/{post_type}/{item_id}/",
            f"https://www.douyin.com/share/{post_type}/{item_id}/",
            f"https://www.iesdouyin.com/share/{alt_type}/{item_id}/",
            f"https://www.douyin.com/share/{alt_type}/{item_id}/",
        ]

        for url in endpoints:
            try:
                resp = curl_get(url, headers=headers, impersonate="chrome120", timeout=3.0)
                if resp.status_code != 200:
                    continue
                html = resp.text
                match = re.search(r'window\._ROUTER_DATA\s*=\s*(\{.+?\});?\s*</script>', html, re.S)
                if not match:
                    match = re.search(r'window\._SSR_DATA\s*=\s*(\{.+?\});?\s*</script>', html, re.S)
                if not match:
                    continue

                router_data = json.loads(match.group(1))
                loader_data = router_data.get("loaderData", {}) or router_data.get("data", {})

                for key, val in loader_data.items():
                    if not isinstance(val, dict):
                        continue
                    item_info = val.get("itemInfo", {})
                    item_struct = (
                        item_info.get("itemStruct")
                        or val.get("itemStruct")
                        or val.get("aweme_detail")
                    )
                    if not item_struct and "videoInfoRes" in val:
                        item_list = val.get("videoInfoRes", {}).get("item_list", [])
                        if item_list:
                            item_struct = item_list[0]
                    if item_struct:
                        return self._parse_douyin_struct(item_struct, item_id)
            except Exception:
                pass
        return None

    # ==================== TIKTOK EXTRACTORS ====================

    def extract_tiktok_tikwm_fast(self, url: str) -> Optional[Dict[str, Any]]:
        """TikTok extraction via TikWM API."""
        try:
            resp = curl_post(
                "https://www.tikwm.com/api/",
                data={"url": url, "hd": "1"},
                impersonate="chrome120",
                timeout=5.0
            )
            if resp.status_code != 200:
                return None
            res_json = resp.json()
            if res_json.get("code") != 0 or not res_json.get("data"):
                return None

            data = res_json["data"]
            item_id = str(data.get("id", ""))
            title = data.get("title") or f"tiktok_{item_id}"
            author = data.get("author", {}) or {}

            # Images check (slideshow)
            raw_images = data.get("images", []) or []
            images_list = []
            for idx, img_url in enumerate(raw_images):
                images_list.append({
                    "index": idx + 1,
                    "image_url": img_url,
                    "is_live_photo": False,
                    "live_video_url": "",
                    "width": 0,
                    "height": 0
                })

            # Video (prefer HD uncompressed stream)
            hd_url = data.get("hdplay") or ""
            play_url = data.get("play") or ""
            if hd_url.startswith("/"):
                hd_url = "https://www.tikwm.com" + hd_url
            if play_url.startswith("/"):
                play_url = "https://www.tikwm.com" + play_url

            video_url = hd_url or play_url
            hd_size = int(data.get("hd_size") or 0)
            std_size = int(data.get("size") or 0)
            data_size = hd_size if (hd_url and hd_size >= std_size) else (std_size or hd_size)
            width = int(data.get("width") or 0)
            height = int(data.get("height") or 0)

            video_data = None
            if video_url:
                video_data = {
                    "url": video_url,
                    "preview_url": play_url or video_url,
                    "cover": data.get("origin_cover") or data.get("cover") or "",
                    "duration": data.get("duration", 0),
                    "width": width,
                    "height": height,
                    "data_size": data_size,
                    "quality_label": "Original HD" if hd_url else "HD"
                }

            # Music
            music_data = {
                "title": data.get("music_info", {}).get("title") or data.get("music", ""),
                "author": data.get("music_info", {}).get("author") or "",
                "url": data.get("music") or data.get("music_info", {}).get("play", ""),
                "cover": data.get("music_info", {}).get("cover", "")
            }

            stats = {
                "likes": data.get("digg_count", 0),
                "comments": data.get("comment_count", 0),
                "shares": data.get("share_count", 0),
                "collects": data.get("collect_count", 0),
                "views": data.get("play_count", 0)
            }

            media_type = "image" if images_list else "video"

            return {
                "platform": "tiktok",
                "id": item_id,
                "title": title,
                "author": {
                    "nickname": author.get("nickname", "TikTok User"),
                    "unique_id": author.get("unique_id", ""),
                    "avatar": author.get("avatar", ""),
                    "uid": str(author.get("id", ""))
                },
                "media_type": media_type,
                "has_live_photo": False,
                "video": video_data,
                "images": images_list,
                "music": music_data,
                "statistics": stats
            }
        except Exception:
            return None

    def extract_tiktok_savetik_fast(self, url: str) -> Optional[Dict[str, Any]]:
        """TikTok fallback extraction via SaveTik."""
        try:
            resp = curl_post(
                "https://savetik.co/api/ajaxSearch",
                data={"q": url, "lang": "en"},
                impersonate="chrome120",
                timeout=6.0
            )
            if resp.status_code != 200:
                return None
            j = resp.json()
            if j.get("status") != "ok" or not j.get("data"):
                return None
            html = j.get("data", "")

            # Extract video download link (prioritize HD button if present)
            hd_links = re.findall(r'href="([^"]+)"[^>]*>[^<]*HD[^<]*</a>', html, re.I)
            dl_links = re.findall(r'href="([^"]+)"[^>]*class="[^"]*tik-button-dl[^"]*"', html)
            if not dl_links:
                dl_links = re.findall(r'href="([^"]+)"', html)

            clean_links = [l for l in (hd_links + dl_links) if l.startswith("http")]
            if not clean_links:
                return None

            video_url = clean_links[0]
            title_match = re.search(r'<h3>(.*?)</h3>', html)
            title = title_match.group(1).strip() if title_match else "tiktok_video"
            # Clean HTML entities
            title = re.sub(r'&amp;', '&', title)
            title = re.sub(r'&#x[0-9a-fA-F]+;', '', title)

            return {
                "platform": "tiktok",
                "id": str(int(time.time())),
                "title": title,
                "author": {
                    "nickname": "TikTok Creator",
                    "unique_id": "",
                    "avatar": "",
                    "uid": ""
                },
                "media_type": "video",
                "has_live_photo": False,
                "video": {
                    "url": video_url,
                    "cover": "",
                    "duration": 0,
                    "width": 0,
                    "height": 0
                },
                "images": [],
                "music": {"title": "", "author": "", "url": "", "cover": ""},
                "statistics": {"likes": 0, "comments": 0, "shares": 0, "collects": 0}
            }
        except Exception:
            return None

    def extract_tiktok_ssstik_fast(self, url: str) -> Optional[Dict[str, Any]]:
        """TikTok fallback extraction via SSSTik."""
        try:
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            }
            s = curl_get("https://ssstik.io/en", headers=headers, impersonate="chrome120", timeout=4.0)
            tt_match = re.search(r"tt:'([\w\d]+)'", s.text)
            if not tt_match:
                return None
            tt_token = tt_match.group(1)

            post_headers = headers | {
                "hx-request": "true",
                "hx-target": "target",
                "hx-current-url": "https://ssstik.io/en",
                "origin": "https://ssstik.io",
                "referer": "https://ssstik.io/en",
            }
            resp = curl_post(
                "https://ssstik.io/abc?url=dl",
                data={"id": url, "locale": "en", "tt": tt_token},
                headers=post_headers,
                impersonate="chrome120",
                timeout=5.0
            )
            if resp.status_code != 200:
                return None
            html = resp.text

            dl_links = re.findall(r'href="([^"]+)"[^>]*class="[^"]*download_link[^"]*"', html)
            if not dl_links:
                dl_links = re.findall(r'href="([^"]+)"', html)

            clean_links = [l for l in dl_links if l.startswith("http")]
            if not clean_links:
                return None

            video_url = clean_links[0]
            title_match = re.search(r'<p class="maintext">([^<]+)</p>', html)
            title = title_match.group(1).strip() if title_match else "tiktok_video"

            return {
                "platform": "tiktok",
                "id": str(int(time.time())),
                "title": title,
                "author": {
                    "nickname": "TikTok Creator",
                    "unique_id": "",
                    "avatar": "",
                    "uid": ""
                },
                "media_type": "video",
                "has_live_photo": False,
                "video": {
                    "url": video_url,
                    "cover": "",
                    "duration": 0,
                    "width": 0,
                    "height": 0
                },
                "images": [],
                "music": {"title": "", "author": "", "url": "", "cover": ""},
                "statistics": {"likes": 0, "comments": 0, "shares": 0, "collects": 0}
            }
        except Exception:
            return None

    # ==================== MAIN EXTRACTION ====================

    async def extract(self, raw_input: str) -> Dict[str, Any]:
        """Main non-blocking, fast extraction method with LRU cache."""
        t_start = time.time()
        url = self.extract_url_from_text(raw_input)
        if not url:
            return {
                "success": False,
                "error": "⚠️ Không tìm thấy đường link hợp lệ trong văn bản bạn dán. Vui lòng bấm 'Chia sẻ' -> 'Sao chép liên kết' trong app TikTok/Douyin rồi dán lại nhé!"
            }

        # Check Cache
        if url in self.cache:
            print(f"[CACHE HIT] {url} returned in {time.time() - t_start:.3f}s")
            return {"success": True, "data": self.cache[url]}

        platform = self.detect_platform(url)

        # Resolve short link only if URL does not already contain a direct 15-21 digit ID
        direct_id_match = re.search(r'(?:/(?:video|note|slides)/|(?:modal_id|aweme_id|item_ids)=)(\d{15,21})', url)
        if direct_id_match:
            real_url = url
        else:
            real_url = await asyncio.to_thread(self.get_real_url_fast, url)
            print(f"[RESOLVE] {url} -> {real_url} in {time.time() - t_start:.2f}s")

        # Extract item ID & post type
        post_type = "video"
        if "/note/" in real_url:
            post_type = "note"
        elif "/slides/" in real_url:
            post_type = "slides"

        item_id = ""
        id_match = re.search(r'(?:/(?:video|note|slides)/|(?:modal_id|aweme_id|item_ids)=)(\d+)', real_url)
        if id_match:
            item_id = id_match.group(1)
        else:
            id_match2 = re.search(r'(\d{15,21})', real_url)
            if id_match2:
                item_id = id_match2.group(1)

        result = None

        if platform == "douyin":
            # 1. Primary Douyin Engine: Persistent Warm Edge Browser Pool (~0.4s via signed XHR)
            if item_id:
                try:
                    aweme_struct = await self.douyin_pool.extract_item(item_id, post_type)
                    if aweme_struct:
                        result = self._parse_douyin_struct(aweme_struct, item_id)
                except Exception as e:
                    print(f"[Douyin Pool Fail] {e}")

            # 2. Fallback SSR Router Data attempt
            if not result and item_id:
                result = await asyncio.to_thread(self.extract_douyin_from_router_fast, item_id, post_type)

        elif platform == "tiktok":
            # 1. Ultra-fast TikWM (~800ms)
            result = await asyncio.to_thread(self.extract_tiktok_tikwm_fast, real_url)
            if not result and real_url != url:
                result = await asyncio.to_thread(self.extract_tiktok_tikwm_fast, url)

            # 2. SaveTik fallback (~1s)
            if not result:
                result = await asyncio.to_thread(self.extract_tiktok_savetik_fast, real_url)
                if not result and real_url != url:
                    result = await asyncio.to_thread(self.extract_tiktok_savetik_fast, url)

            # 3. SSSTik fallback (~1.5s)
            if not result:
                result = await asyncio.to_thread(self.extract_tiktok_ssstik_fast, real_url)

        if result:
            # Store in cache
            if len(self.cache) >= self.max_cache_size:
                self.cache.pop(next(iter(self.cache)))
            self.cache[url] = result
            print(f"[TOTAL EXTRACT TIME] {time.time() - t_start:.2f}s")
            return {"success": True, "data": result}
        else:
            print(f"[FAILED] took {time.time() - t_start:.2f}s")
            return {
                "success": False,
                "error": "Không thể lấy nội dung từ liên kết này. Video có thể đang ở chế độ riêng tư, bị giới hạn khu vực hoặc đã bị xóa."
            }

extractor_instance = FastMediaExtractor()
