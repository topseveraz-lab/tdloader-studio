import os
import sys

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import io
import re
import json
import time
import socket
import zipfile
import asyncio
import struct
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional, List, Dict, Any
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from curl_cffi.requests import get as curl_get
import requests
import uvicorn

from extractor_manager import extractor_instance
from shortcut_builder import generate_signed_shortcut

BASE_DIR = Path(__file__).resolve().parent
DOWNLOADS_DIR = BASE_DIR / "downloads"
DOWNLOADS_DIR.mkdir(exist_ok=True)
HISTORY_FILE = BASE_DIR / "history.json"

app = FastAPI(title="TikTok & Douyin Media Studio", version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Request Models
class ParseRequest(BaseModel):
    url: str

class SaveLocalRequest(BaseModel):
    title: str
    platform: str
    items: List[dict]  # list of { "url": "...", "filename": "...", "type": "..." }

class ExportLivePhotoRequest(BaseModel):
    title: str = "LivePhoto"
    platform: str = "douyin"
    items: List[dict]  # list of { "image_url": "...", "live_video_url": "...", "index": 1 }

def sanitize_filename(name: str, max_len: int = 100) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|\r\n\t]', '_', name)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    cleaned = cleaned.rstrip(". ")
    if "." in cleaned:
        stem, ext = cleaned.rsplit(".", 1)
        ext = "." + ext[:10]  # preserve valid extension like .mp4, .jpg, .zip
        stem = stem[:max(10, max_len - len(ext))].rstrip(". ")
        return (stem + ext) if stem else f"file{ext}"
    return cleaned[:max_len] if cleaned else "media_file"

def get_cdn_headers(url: str, platform: str = "") -> dict:
    """Smartly determine appropriate headers and Referer to bypass CDN 403."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    }
    url_lower = url.lower()
    plat_lower = platform.lower()

    douyin_cdns = [
        "douyin.com", "iesdouyin.com", "douyinvod.com", "zjcdn.com",
        "byteoversea.com", "snssdk.com", "bytecdn.cn", "zijieapi.com",
        "toutiaovideo.com", "ibytedtos.com", "amemv.com", "bdxiguaimg.com"
    ]

    if any(k in url_lower for k in douyin_cdns) or "douyin" in plat_lower:
        headers["Referer"] = "https://www.douyin.com/"
    elif any(k in url_lower for k in ["tiktokcdn.com", "tiktokcdn-us.com", "tiktok.com", "ttwstatic.com", "tiktokv.com"]) or "tiktok" in plat_lower:
        headers["Referer"] = "https://www.tiktok.com/"
    elif "tikwm.com" in url_lower:
        headers["Referer"] = "https://www.tikwm.com/"
    elif "savetik.co" in url_lower or "snapcdn.app" in url_lower:
        headers["Referer"] = "https://savetik.co/"
    return headers

def fetch_bytes_with_fallback(url: str, headers: dict) -> Optional[bytes]:
    """Fetch raw binary content with multi-connection parallel Range acceleration and fallback."""
    # 0. Probe Range support for fast parallel chunk downloading on large HD/Master videos (> 1.5 MB)
    try:
        probe_headers = dict(headers)
        probe_headers["Range"] = "bytes=0-0"
        probe = curl_get(url, headers=probe_headers, impersonate="chrome120", allow_redirects=True, timeout=8)
        if probe.status_code == 206:
            cr = probe.headers.get("content-range") or probe.headers.get("Content-Range") or ""
            if "/" in cr:
                total_size = int(cr.rsplit("/", 1)[-1])
                resolved_url = probe.url or url
                if total_size > 1536 * 1024:
                    num_parts = 8 if total_size > 6 * 1024 * 1024 else 4
                    part_size = (total_size + num_parts - 1) // num_parts

                    def _fetch_chunk(idx: int) -> Optional[bytes]:
                        start = idx * part_size
                        end = min(total_size - 1, (idx + 1) * part_size - 1)
                        if start > end:
                            return b""
                        ch_headers = dict(headers)
                        ch_headers["Range"] = f"bytes={start}-{end}"
                        for _ in range(2):
                            try:
                                r = curl_get(resolved_url, headers=ch_headers, impersonate="chrome120", allow_redirects=True, timeout=30)
                                if r.status_code in (200, 206) and r.content:
                                    return r.content
                            except Exception:
                                pass
                        return None

                    with ThreadPoolExecutor(max_workers=num_parts) as pool:
                        parts = list(pool.map(_fetch_chunk, range(num_parts)))
                    if all(p is not None for p in parts):
                        joined = b"".join(parts)
                        if len(joined) == total_size:
                            return joined
    except Exception:
        pass

    # 1. curl_cffi with full headers
    try:
        resp = curl_get(url, headers=headers, impersonate="chrome120", allow_redirects=True, timeout=90)
        if resp.status_code == 200 and resp.content:
            expected_len = int(resp.headers.get("content-length") or 0)
            if not expected_len or len(resp.content) >= expected_len:
                return resp.content
    except Exception:
        pass

    # 2. curl_cffi without Referer (some CDNs reject foreign referers)
    try:
        clean_headers = {"User-Agent": headers.get("User-Agent", "Mozilla/5.0")}
        resp = curl_get(url, headers=clean_headers, impersonate="chrome120", allow_redirects=True, timeout=90)
        if resp.status_code == 200 and resp.content:
            expected_len = int(resp.headers.get("content-length") or 0)
            if not expected_len or len(resp.content) >= expected_len:
                return resp.content
    except Exception:
        pass

    # 3. Standard requests library fallback
    try:
        resp = requests.get(url, headers=headers, allow_redirects=True, timeout=90)
        if resp.status_code == 200 and resp.content:
            return resp.content
    except Exception:
        pass

    return None


def ensure_compatible_mp4(video_bytes: bytes) -> bytes:
    """
    Ensure downloaded video is 100% lossless (`-c copy`, zero re-encoding / zero generation loss)
    inside a standard ISO MP4 container (`ftypisom` + `moov` at start via `+faststart`):
    - If already ISO MP4 (`ftypisom`) with `moov` at start and standard codec tag -> return immediately (0ms).
    - If QuickTime (`ftypqt` from `ratio=default`), `moov` at end, or `bvc1` tag -> lossless remux in ~0.1s.
    """
    if not video_bytes or len(video_bytes) < 256:
        return video_bytes

    head = video_bytes[:65536]
    tail = video_bytes[-131072:] if len(video_bytes) > 65536 else b""
    is_qt = b"ftypqt" in video_bytes[:32]
    has_bvc1 = b"bvc1" in head or b"bvc1" in tail
    has_hev1 = b"hev1" in head or b"hev1" in tail

    # Already standard ISO MP4 with moov header at the beginning and iOS-compatible avc1/hvc1 tag
    if not is_qt and b"moov" in head and not has_bvc1 and not has_hev1:
        return video_bytes

    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = Path(tmpdir) / "in_video.mp4"
        out_path = Path(tmpdir) / "out_video.mp4"
        in_path.write_bytes(video_bytes)

        cmd = ["ffmpeg", "-y", "-i", str(in_path), "-c", "copy"]
        if has_bvc1 or has_hev1 or b"hvc1" in head or b"hvc1" in tail:
            cmd += ["-tag:v", "hvc1"]
        cmd += ["-movflags", "+faststart", str(out_path)]

        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0 and out_path.exists() and out_path.stat().st_size > 1024:
            return out_path.read_bytes()

    return video_bytes

def ensure_jpeg(img_bytes: bytes) -> bytes:
    """Ensure image is genuine JPEG format (convert from WebP/PNG if needed for Apple Live Photo)."""
    if img_bytes[:2] == b"\xff\xd8":
        return img_bytes
    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = Path(tmpdir) / "in_img"
        out_path = Path(tmpdir) / "out.jpg"
        in_path.write_bytes(img_bytes)
        cmd = ["ffmpeg", "-y", "-i", str(in_path), "-q:v", "1", str(out_path)]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0 and out_path.exists():
            return out_path.read_bytes()
    return img_bytes

def inject_apple_live_photo_xmp(jpeg_bytes: bytes, asset_id: str) -> bytes:
    """Inject Apple Live Photo ContentIdentifier into JPEG XMP metadata."""
    xmp_str = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:apple_fi="http://ns.apple.com/faceinfo/1.0/"\n'
        '    xmlns:MakerApple="http://ns.apple.com/photos/1.0/image/">\n'
        f'   <apple_fi:ContentIdentifier>{asset_id}</apple_fi:ContentIdentifier>\n'
        f'   <MakerApple:ContentIdentifier>{asset_id}</MakerApple:ContentIdentifier>\n'
        '  </rdf:Description>\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>'
    )
    xmp_header = b"http://ns.adobe.com/xap/1.0/\x00"
    xmp_payload = xmp_header + xmp_str.encode("utf-8")
    app1_marker = b"\xff\xe1"
    length = len(xmp_payload) + 2
    app1_segment = app1_marker + struct.pack(">H", length) + xmp_payload

    if jpeg_bytes[:2] == b"\xff\xd8":
        return jpeg_bytes[:2] + app1_segment + jpeg_bytes[2:]
    return jpeg_bytes

def convert_mp4_to_apple_mov(mp4_bytes: bytes, asset_id: str) -> bytes:
    """Convert MP4 to Apple QuickTime MOV with com.apple.quicktime.content.identifier."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_in = Path(tmpdir) / "in.mp4"
        tmp_out = Path(tmpdir) / "out.mov"
        tmp_in.write_bytes(mp4_bytes)

        cmd = [
            "ffmpeg", "-y", "-i", str(tmp_in),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
            "-movflags", "use_metadata_tags",
            "-metadata", f"com.apple.quicktime.content.identifier={asset_id}",
            "-metadata", "com.apple.quicktime.still-image-time=0",
            "-f", "mov",
            str(tmp_out)
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0 and tmp_out.exists():
            return tmp_out.read_bytes()
        return mp4_bytes

def load_history() -> list:
    if HISTORY_FILE.exists():
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []

def save_history_item(item: dict):
    history = load_history()
    history.insert(0, item)
    history = history[:100]
    try:
        HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"Error saving history: {e}")

@app.on_event("startup")
async def startup_event():
    # Pre-warm Douyin browser at boot on Windows; lazy-start on Linux/Cloud to keep idle RAM ~45MB (Render 512MB safe)
    if sys.platform == "win32":
        asyncio.create_task(extractor_instance.douyin_pool.ensure_warm_page())
    # Pre-sign default iPhone Shortcut in background
    cloud_host = (
        os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
        or os.environ.get("SPACE_HOST", "").strip()
    )
    if cloud_host:
        default_api = f"https://{cloud_host}/api/ios/parse"
    else:
        port = int(os.environ.get("PORT", "8000"))
        default_api = f"http://{get_local_lan_ip()}:{port}/api/ios/parse"
    asyncio.create_task(asyncio.to_thread(generate_signed_shortcut, default_api, "full"))

@app.on_event("shutdown")
async def shutdown_event():
    try:
        await extractor_instance.douyin_pool.close()
    except Exception:
        pass

@app.post("/api/parse")
async def parse_url(req: ParseRequest):
    if not req.url:
        raise HTTPException(status_code=400, detail="Vui lòng cung cấp link TikTok hoặc Douyin.")
    
    result = await extractor_instance.extract(req.url)
    return result

@app.get("/api/download")
async def download_file(
    request: Request,
    url: str,
    filename: str = "media.mp4",
    platform: str = "douyin",
    inline: int = 0
):
    """Proxy stream/file download to bypass CDN 403 Forbidden and ensure 100% MP4 compatibility."""
    if not url:
        raise HTTPException(status_code=400, detail="URL không hợp lệ")

    safe_name = sanitize_filename(filename)
    encoded_filename = quote(safe_name)
    headers = get_cdn_headers(url, platform)

    # When downloading a video file to device (inline == 0 and .mp4, excluding explicit _RAW_HEVC.mp4):
    # Fetch with parallel Range acceleration and normalize container/codec to standard H.264 MP4
    if not inline and safe_name.lower().endswith(".mp4") and not safe_name.upper().endswith("_RAW_HEVC.MP4"):
        raw_bytes = await asyncio.to_thread(fetch_bytes_with_fallback, url, headers)
        if raw_bytes:
            compat_bytes = await asyncio.to_thread(ensure_compatible_mp4, raw_bytes)
            return Response(
                content=compat_bytes,
                media_type="video/mp4",
                headers={
                    "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}",
                    "Content-Length": str(len(compat_bytes)),
                    "Access-Control-Expose-Headers": "Content-Disposition, Content-Length",
                }
            )

    range_header = request.headers.get("range")
    if range_header and inline:
        headers["Range"] = range_header

    resp = None

    # Try curl_cffi streaming first (120s timeout so large HD videos never truncate mid-download)
    try:
        resp = curl_get(
            url,
            headers=headers,
            impersonate="chrome120",
            stream=True,
            allow_redirects=True,
            timeout=120
        )
        if resp.status_code not in (200, 206):
            resp = None
    except Exception:
        resp = None

    # Fallback to requests streaming if needed
    if resp is None:
        try:
            resp = requests.get(url, headers=headers, stream=True, allow_redirects=True, timeout=120)
            if resp.status_code not in (200, 206):
                raise HTTPException(status_code=resp.status_code, detail=f"Không thể tải file từ CDN: HTTP {resp.status_code}")
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Lỗi khi truyền dữ liệu: {str(e)}")

    content_type = resp.headers.get("content-type", "application/octet-stream")
    if safe_name.lower().endswith(".mp4") and ("octet-stream" in content_type or "video" not in content_type):
        content_type = "video/mp4"
    elif safe_name.lower().endswith((".jpg", ".jpeg")) and "image" not in content_type:
        content_type = "image/jpeg"

    disposition = "inline" if inline else f"attachment; filename*=UTF-8''{encoded_filename}"
    out_headers = {
        "Content-Disposition": disposition,
        "Access-Control-Expose-Headers": "Content-Disposition, Content-Length, Content-Range, Accept-Ranges",
    }

    for h_key in ("content-length", "content-range", "accept-ranges"):
        val = resp.headers.get(h_key)
        if val:
            out_headers[h_key.title()] = val

    def iterfile():
        try:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            try:
                resp.close()
            except Exception:
                pass

    return StreamingResponse(
        iterfile(),
        status_code=resp.status_code,
        media_type=content_type,
        headers=out_headers
    )

@app.post("/api/save_local")
async def save_local(req: SaveLocalRequest):
    """Download and save directly to local downloads/ directory."""
    folder_name = sanitize_filename(f"[{req.platform.upper()}] {req.title}")
    target_dir = DOWNLOADS_DIR / folder_name
    target_dir.mkdir(parents=True, exist_ok=True)

    saved_files = []
    for item in req.items:
        u = item.get("url")
        fname = sanitize_filename(item.get("filename", "file"))
        if not u:
            continue
        headers = get_cdn_headers(u, req.platform)
        content = await asyncio.to_thread(fetch_bytes_with_fallback, u, headers)
        if content:
            if fname.lower().endswith(".mp4"):
                content = await asyncio.to_thread(ensure_compatible_mp4, content)
            file_path = target_dir / fname
            file_path.write_bytes(content)
            saved_files.append(str(file_path))
        else:
            print(f"Error saving {fname}: could not fetch content")

    # Record history
    save_history_item({
        "title": req.title,
        "platform": req.platform,
        "folder": str(target_dir),
        "files_count": len(saved_files),
        "created_at": str(asyncio.get_event_loop().time())
    })

    return {
        "success": True,
        "saved_count": len(saved_files),
        "folder": str(target_dir),
        "files": saved_files
    }

@app.post("/api/download_zip")
async def download_zip(req: SaveLocalRequest):
    """Bundle items on-the-fly into a zip file and stream to browser."""
    zip_buffer = io.BytesIO()

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in req.items:
            u = item.get("url")
            fname = sanitize_filename(item.get("filename", "file"))
            if not u:
                continue
            headers = get_cdn_headers(u, req.platform)
            content = await asyncio.to_thread(fetch_bytes_with_fallback, u, headers)
            if content:
                if fname.lower().endswith(".mp4"):
                    content = await asyncio.to_thread(ensure_compatible_mp4, content)
                zf.writestr(fname, content)
            else:
                print(f"Zip item error: could not fetch {fname}")

    zip_buffer.seek(0)
    safe_zip_name = sanitize_filename(f"{req.platform}_{req.title}.zip")
    encoded_name = quote(safe_zip_name)

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )

@app.post("/api/export_apple_live_photo")
async def export_apple_live_photo(req: ExportLivePhotoRequest):
    """
    Export paired Apple Live Photos (.JPG + .MOV) with matching Apple ContentIdentifier UUIDs.
    Recognized by iOS Photos app upon AirDrop or 3uTools import.
    """
    zip_buffer = io.BytesIO()

    guide_text = (
        "======================================================================\n"
        "HƯỚNG DẪN CÀI ĐẶT ẢNH LIVE PHOTO VÀO IPHONE / IPAD\n"
        "======================================================================\n\n"
        "Bạn vừa tải về gói Live Photo chuẩn Apple từ TikTok & Douyin Media Studio.\n"
        "Trong gói này, mỗi ảnh Live Photo là một CẶP FILE ĐỒNG BỘ:\n"
        "- IMG_xxxx.JPG: Ảnh tĩnh sắc nét gốc (đã nhúng Apple Content Identifier).\n"
        "- IMG_xxxx.MOV: Video động QuickTime (đã nhúng Apple Metadata Atom).\n\n"
        "Để iPhone nhận diện đúng thành ảnh LIVE (có nút LIVE, chạm giữ chuyển động):\n\n"
        "----------------------------------------------------------------------\n"
        "CÁCH 1: DÙNG MÁY TÍNH VỚI 3uTools (ĐƠN GIẢN NHẤT TRÊN WINDOWS)\n"
        "----------------------------------------------------------------------\n"
        "1. Mở phần mềm 3uTools trên máy tính (nếu chưa có, tải miễn phí tại 3u.com).\n"
        "2. Cắm cáp kết nối iPhone với máy tính -> Mở khóa màn hình và bấm 'Tin cậy'.\n"
        "3. Trên 3uTools, vào mục: Photos (Ảnh) -> Chọn tab 'Live Photos' ở thanh bên trái.\n"
        "4. Bấm 'Import Live Photo' (Nhập Live Photo) -> Chọn cả 2 file (.JPG và .MOV).\n"
        "5. 3uTools sẽ tự động nạp thẳng vào Cuộn camera iPhone thành 1 tấm Live Photo xịn 100%!\n\n"
        "----------------------------------------------------------------------\n"
        "CÁCH 2: DÙNG AIRDROP (TỪ MACBOOK SANG IPHONE)\n"
        "----------------------------------------------------------------------\n"
        "1. Chọn cùng lúc cả 2 file IMG_xxxx.JPG và IMG_xxxx.MOV.\n"
        "2. Bấm chuột phải -> Share -> AirDrop sang iPhone của bạn.\n"
        "3. iOS sẽ tự động nhận diện cặp file và gộp thành 1 ảnh Live Photo duy nhất.\n\n"
        "----------------------------------------------------------------------\n"
        "CÁCH 3: TẠO LIVE PHOTO TRỰC TIẾP TRÊN IPHONE (TIỆN LỢI NHẤT)\n"
        "----------------------------------------------------------------------\n"
        "Nếu bạn không có cáp hoặc muốn thao tác nhanh ngay trên điện thoại:\n"
        "1. Bạn chỉ cần tải file '🎬 Video Live (.mp4)' về điện thoại.\n"
        "2. Vào App Store tải ứng dụng miễn phí: 'intoLive' hoặc 'Live Studio'.\n"
        "3. Mở app -> Chọn video vừa tải -> Bấm 'Tạo Live Photo' -> Lưu vào Thư viện ảnh.\n"
        "4. Bạn sẽ có ngay một ảnh Live Photo chuẩn để xem hoặc cài làm hình nền động!\n"
        "======================================================================\n"
    )

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Huong_Dan_Cai_Live_Photo_Vao_iPhone.txt", guide_text.encode("utf-8"))

        count = 0
        for idx, item in enumerate(req.items, start=1):
            img_url = item.get("image_url")
            vid_url = item.get("live_video_url")
            item_index = item.get("index", idx)

            if not img_url or not vid_url:
                continue

            headers_img = get_cdn_headers(img_url, req.platform)
            img_bytes = fetch_bytes_with_fallback(img_url, headers_img)

            headers_vid = get_cdn_headers(vid_url, req.platform)
            vid_bytes = fetch_bytes_with_fallback(vid_url, headers_vid)

            if not img_bytes or not vid_bytes:
                continue

            asset_id = str(uuid.uuid4()).upper()

            jpg_data = ensure_jpeg(img_bytes)
            jpg_apple = inject_apple_live_photo_xmp(jpg_data, asset_id)
            mov_apple = convert_mp4_to_apple_mov(vid_bytes, asset_id)

            base_name = f"IMG_{item_index:04d}"
            zf.writestr(f"{base_name}.JPG", jpg_apple)
            zf.writestr(f"{base_name}.MOV", mov_apple)
            count += 1

    zip_buffer.seek(0)
    safe_name = sanitize_filename(f"[Apple_LivePhoto]_{req.title}.zip")
    encoded_name = quote(safe_name)

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )

@app.get("/api/open_folder")
async def open_folder(folder_path: Optional[str] = None):
    """Open downloaded folder in Windows Explorer."""
    path = Path(folder_path) if folder_path else DOWNLOADS_DIR
    if not path.exists():
        path = DOWNLOADS_DIR
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        return {"success": True, "path": str(path)}
    except Exception as e:
        return {"success": False, "error": str(e)}

@app.get("/api/history")
async def get_history():
    return {"history": load_history()}

# ==================== iOS SHORTCUT & MOBILE API ====================

IOS_MEDIA_CACHE: Dict[str, Dict[str, Any]] = {}
IOS_CACHE_TTL_SECONDS = 1800  # 30 minutes
IOS_CACHE_MAX_ITEMS = 300


def get_local_lan_ip() -> str:
    """Detect the primary active LAN IPv4 address for iPhone Wi-Fi connection."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


def get_public_base_url(request: Request) -> str:
    """Resolve base URL respecting reverse proxies (Hugging Face Spaces / Cloudflare / Render) or LAN IP."""
    fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    host = fwd_host or request.headers.get("host") or ""
    space_host = os.environ.get("SPACE_HOST", "").strip()

    if space_host and (not host or host.startswith(("127.0.0.1", "localhost", "0.0.0.0"))):
        return f"https://{space_host}".rstrip("/")

    proto = fwd_proto or request.url.scheme or "http"
    https_domains = (
        ".hf.space",
        ".trycloudflare.com",
        ".onrender.com",
        ".up.railway.app",
        ".fly.dev",
        ".snapdeploy.dev",
        ".snapdeploy.app",
        ".clawcloudrun.com",
        ".leapcell.dev",
    )
    if any(host.lower().endswith(d) for d in https_domains):
        proto = "https"

    if not host or host.startswith(("127.0.0.1", "localhost")):
        lan_ip = get_local_lan_ip()
        port = request.url.port or int(os.environ.get("PORT", "8000"))
        return f"http://{lan_ip}:{port}"
    return f"{proto}://{host}".rstrip("/")


@app.get("/health")
async def health_check():
    return {"status": "ok", "service": "tdloader-studio"}


def _prune_ios_cache() -> None:
    now = time.time()
    expired = [k for k, v in IOS_MEDIA_CACHE.items() if now - v.get("ts", 0) > IOS_CACHE_TTL_SECONDS]
    for k in expired:
        IOS_MEDIA_CACHE.pop(k, None)
    while len(IOS_MEDIA_CACHE) > IOS_CACHE_MAX_ITEMS:
        oldest = next(iter(IOS_MEDIA_CACHE))
        IOS_MEDIA_CACHE.pop(oldest, None)


def _register_ios_media(cdn_url: str, platform: str, kind: str, filename: str) -> str:
    _prune_ios_cache()
    token = uuid.uuid4().hex[:12]
    ext = ".mp4" if kind == "video" else ".jpg"
    IOS_MEDIA_CACHE[token] = {
        "cdn_url": cdn_url,
        "platform": platform,
        "kind": kind,
        "filename": sanitize_filename(filename),
        "ts": time.time(),
    }
    return f"{token}{ext}"


async def _extract_url_param_from_request(request: Request, url_query: Optional[str] = None) -> tuple[str, str]:
    """
    Flexibly accept URL & live_mode from ANY iOS Shortcut input format:
    query param, JSON body, form-urlencoded/multipart, or raw plain text.
    """
    raw_url = (url_query or "").strip()
    live_mode = request.query_params.get("live_mode", "video").strip().lower()

    if not raw_url:
        content_type = (request.headers.get("content-type") or "").lower()
        body_bytes = await request.body()
        body_text = body_bytes.decode("utf-8", errors="ignore").strip()

        if body_text:
            if "application/json" in content_type or body_text.startswith("{"):
                try:
                    payload = json.loads(body_text)
                    if isinstance(payload, dict):
                        raw_url = str(payload.get("url") or payload.get("link") or payload.get("text") or "").strip()
                        if payload.get("live_mode"):
                            live_mode = str(payload["live_mode"]).strip().lower()
                except Exception:
                    raw_url = body_text
            elif "application/x-www-form-urlencoded" in content_type:
                from urllib.parse import parse_qs
                parsed = parse_qs(body_text)
                raw_url = (parsed.get("url") or parsed.get("link") or parsed.get("text") or [""])[0].strip()
                if parsed.get("live_mode"):
                    live_mode = parsed["live_mode"][0].strip().lower()
            else:
                raw_url = body_text

    if live_mode not in ("video", "image", "both"):
        live_mode = "video"
    return raw_url, live_mode


@app.get("/api/ios/info")
async def ios_info(request: Request):
    """Return LAN IP, current base URL, and 1-click install / API endpoints for iPhone."""
    lan_ip = get_local_lan_ip()
    base_url = get_public_base_url(request)
    shortcut_dl_url = f"{base_url}/api/ios/TDLoader_Studio.shortcut"
    return {
        "success": True,
        "lan_ip": lan_ip,
        "port": request.url.port or 8000,
        "base_url": base_url,
        "ios_page_url": f"{base_url}/ios",
        "install_url": f"{base_url}/install",
        "shortcut_download_url": shortcut_dl_url,
        "api_parse_url": f"{base_url}/api/ios/parse",
        "api_direct_url": f"{base_url}/api/ios/direct",
    }


@app.get("/api/ios/TDLoader_Studio.shortcut")
@app.get("/api/ios/install.shortcut")
async def ios_download_signed_shortcut(request: Request, mode: str = "full"):
    """Generate and serve a genuine Apple AEA1 signed .shortcut file configured for this server."""
    base_url = get_public_base_url(request)
    clean_mode = "direct" if mode == "direct" else "full"
    target_api = f"{base_url}/api/ios/direct" if clean_mode == "direct" else f"{base_url}/api/ios/parse"
    fname = "TDLoader_Nhanh.shortcut" if clean_mode == "direct" else "TDLoader_Studio.shortcut"

    shortcut_bytes, is_signed = await asyncio.to_thread(
        generate_signed_shortcut, target_api, clean_mode, fname
    )
    if not is_signed:
        raise HTTPException(
            status_code=503,
            detail="Không thể ký chứng chỉ Apple (.shortcut) lúc này. Vui lòng kiểm tra kết nối Internet trên máy tính và thử lại."
        )

    return Response(
        content=shortcut_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Content-Length": str(len(shortcut_bytes)),
            "X-Shortcut-Signed-Format": "AEA1",
            "Cache-Control": "no-store",
        },
    )


@app.get("/install", response_class=HTMLResponse)
async def ios_one_click_install(request: Request, mode: str = "full"):
    """1-click download & install page for genuine Apple AEA1 signed .shortcut on iOS 15-26."""
    base_url = get_public_base_url(request)
    clean_mode = "direct" if mode == "direct" else "full"
    shortcut_name = "TDLoader Nhanh" if clean_mode == "direct" else "TDLoader Studio"
    dl_url = f"{base_url}/api/ios/TDLoader_Studio.shortcut" + ("?mode=direct" if clean_mode == "direct" else "")
    qr_target = f"{base_url}/install" + ("?mode=direct" if clean_mode == "direct" else "")

    html = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>Cài Phím tắt {shortcut_name}</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
    body {{
      min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 1.25rem;
      background: radial-gradient(circle at 20% 20%, rgba(0,242,234,0.14), transparent 45%),
                  radial-gradient(circle at 80% 80%, rgba(255,0,79,0.14), transparent 45%), #0b0f19;
      color: #f8fafc;
    }}
    .card {{
      width: 100%; max-width: 460px; background: rgba(19, 27, 46, 0.9);
      border: 1px solid rgba(255,255,255,0.1); border-radius: 24px; padding: 1.85rem 1.4rem;
      text-align: center; box-shadow: 0 20px 50px rgba(0,0,0,0.5); backdrop-filter: blur(16px);
    }}
    .icon {{
      width: 68px; height: 68px; margin: 0 auto 0.9rem; border-radius: 18px;
      background: linear-gradient(135deg, #00f2ea 0%, #ff004f 100%);
      display: flex; align-items: center; justify-content: center;
      font-size: 28px; font-weight: 800; color: #fff; box-shadow: 0 0 30px rgba(0,242,234,0.3);
    }}
    h1 {{ font-size: 1.4rem; margin-bottom: 0.45rem; }}
    p {{ color: #94a3b8; font-size: 0.9rem; line-height: 1.55; margin-bottom: 1.15rem; }}
    .inapp-warn {{
      display: none; text-align: left; background: rgba(245,158,11,0.14);
      border: 1px solid rgba(245,158,11,0.45); color: #fde68a;
      border-radius: 14px; padding: 0.85rem 1rem; font-size: 0.86rem;
      line-height: 1.5; margin-bottom: 1rem;
    }}
    .btn-install {{
      display: block; width: 100%; padding: 1rem 1.25rem; border-radius: 16px; border: none;
      background: linear-gradient(135deg, #00f2ea 0%, #ff004f 100%);
      color: #fff; font-size: 1.05rem; font-weight: 800; text-decoration: none;
      box-shadow: 0 10px 25px rgba(255,0,79,0.3); margin-bottom: 0.9rem;
    }}
    .steps {{
      text-align: left; background: rgba(11,15,25,0.65); border: 1px solid rgba(255,255,255,0.08);
      border-radius: 16px; padding: 1rem; font-size: 0.86rem; color: #cbd5e1; line-height: 1.65;
      margin-bottom: 1rem;
    }}
    .steps strong {{ color: #00f2ea; }}
    .qr-wrap {{
      background: #fff; width: 185px; height: 185px; margin: 0.75rem auto 0.75rem;
      border-radius: 16px; padding: 10px; display: flex; align-items: center; justify-content: center;
    }}
    .qr-wrap img {{ width: 100%; height: 100%; }}
    .note {{ font-size: 0.78rem; color: #94a3b8; margin-top: 0.5rem; }}
    .badge {{
      display: inline-block; padding: 0.3rem 0.75rem; border-radius: 999px; font-size: 0.78rem;
      font-weight: 700; background: rgba(16,185,129,0.15); color: #34d399;
      border: 1px solid rgba(16,185,129,0.3); margin-bottom: 0.9rem;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">TD</div>
    <div class="badge">✓ Đã ký chuẩn Apple (AEA1)</div>
    <h1>{shortcut_name}</h1>
    <p>Tải Video HD/4K không logo, Album ảnh &amp; Live Photo từ TikTok / Douyin và lưu thẳng vào <strong>Thư viện ảnh iPhone</strong>.</p>

    <div id="inappWarn" class="inapp-warn">
      ⚠️ <strong>Bạn đang mở bằng trình duyệt trong ứng dụng (Zalo / Messenger)!</strong><br />
      Hãy bấm biểu tượng <strong>⋯</strong> hoặc <strong>Safari (la bàn)</strong> ở góc màn hình → chọn <strong>"Mở bằng Safari"</strong> để tải &amp; cài phím tắt ngay!
    </div>

    <a id="btnDownloadShortcut" class="btn-install" href="{dl_url}">
      📲 Tải &amp; Cài Phím tắt (.shortcut)
    </a>

    <div class="steps">
      <strong>Cách cài chỉ trong 5 giây trên Safari iPhone:</strong><br />
      1. Bấm nút <strong>"Tải &amp; Cài Phím tắt"</strong> ở trên → chọn <strong>Tải về (Download)</strong>.<br />
      2. Chạm biểu tượng <strong>⬇️ Tải về</strong> trên thanh địa chỉ Safari → chạm tệp <strong>TDLoader_Studio.shortcut</strong>.<br />
      3. iPhone tự mở app Phím tắt → bấm <strong>"Thêm phím tắt"</strong> là xong!
    </div>

    <div id="desktopQr" style="display:none;">
      <p style="margin-bottom:0.4rem; color:#e2e8f0; font-weight:600;">Mở Camera iPhone quét mã này để mở bằng Safari:</p>
      <div class="qr-wrap">
        <img src="/api/ios/qr?text={quote(qr_target, safe='')}" alt="QR cài phím tắt iPhone" />
      </div>
    </div>

    <div class="note">
      Máy chủ: <code style="color:#00f2ea;">{base_url}</code><br />
      <a href="/ios" style="color:#94a3b8;">Mở trang công cụ iPhone đầy đủ</a>
    </div>
  </div>

  <script>
    const ua = navigator.userAgent || "";
    const isIOS = /iPad|iPhone|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    const isInApp = /Zalo|FBAN|FBAV|Messenger|Instagram|Line|MicroMessenger/i.test(ua);
    if (isInApp) {{
      document.getElementById("inappWarn").style.display = "block";
    }}
    if (!isIOS) {{
      document.getElementById("desktopQr").style.display = "block";
    }}
  </script>
</body>
</html>"""
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})


@app.get("/api/ios/qr")
async def ios_qr(request: Request, text: Optional[str] = None):
    """Generate a crisp local SVG QR code for scanning with iPhone Camera."""
    target = (text or "").strip() or f"{get_public_base_url(request)}/ios"
    try:
        import qrcode
        import qrcode.image.svg

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(target)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        svg_bytes = buf.getvalue()
        return Response(content=svg_bytes, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Không thể tạo mã QR: {e}")


@app.api_route("/api/ios/parse", methods=["GET", "POST"])
async def ios_parse(request: Request, url: Optional[str] = Query(default=None)):
    """
    Dedicated Apple Shortcuts endpoint.
    Returns a clean JSON payload with short iOS-compatible media URLs ready to loop & Save to Photo Album.
    """
    raw_url, live_mode = await _extract_url_param_from_request(request, url)
    if not raw_url:
        return JSONResponse({
            "success": False,
            "count": 0,
            "urls": [],
            "message": "⚠️ Chưa nhận được link TikTok/Douyin. Hãy sao chép link hoặc chia sẻ từ app rồi chạy lại Phím tắt!",
        })

    result = await extractor_instance.extract(raw_url)
    if not result.get("success") or not result.get("data"):
        err_msg = result.get("error") or "Không thể phân tích liên kết này."
        return JSONResponse({
            "success": False,
            "count": 0,
            "urls": [],
            "message": f"❌ {err_msg}",
        })

    data = result["data"]
    platform = data.get("platform", "douyin")
    media_type = data.get("media_type", "video")
    title = data.get("title") or f"{platform}_{data.get('id', 'media')}"
    base_url = get_public_base_url(request)

    media_urls: List[str] = []
    quality_label = ""

    if media_type == "video" and data.get("video") and data["video"].get("url"):
        vid = data["video"]
        quality_label = vid.get("quality_label") or ""
        tok_name = _register_ios_media(vid["url"], platform, "video", f"{platform}_{title}.mp4")
        media_urls.append(f"{base_url}/api/ios/media/{tok_name}")
    elif data.get("images"):
        for idx, img in enumerate(data["images"], start=1):
            is_live = bool(img.get("is_live_photo") and img.get("live_video_url"))
            if is_live:
                if live_mode in ("video", "both"):
                    tok_vid = _register_ios_media(
                        img["live_video_url"], platform, "video", f"{platform}_{title}_live_{idx:02d}.mp4"
                    )
                    media_urls.append(f"{base_url}/api/ios/media/{tok_vid}")
                if live_mode in ("image", "both") and img.get("image_url"):
                    tok_img = _register_ios_media(
                        img["image_url"], platform, "image", f"{platform}_{title}_{idx:02d}.jpg"
                    )
                    media_urls.append(f"{base_url}/api/ios/media/{tok_img}")
            elif img.get("image_url"):
                tok_img = _register_ios_media(
                    img["image_url"], platform, "image", f"{platform}_{title}_{idx:02d}.jpg"
                )
                media_urls.append(f"{base_url}/api/ios/media/{tok_img}")
    elif data.get("video") and data["video"].get("url"):
        vid = data["video"]
        quality_label = vid.get("quality_label") or ""
        tok_name = _register_ios_media(vid["url"], platform, "video", f"{platform}_{title}.mp4")
        media_urls.append(f"{base_url}/api/ios/media/{tok_name}")

    if not media_urls:
        return JSONResponse({
            "success": False,
            "count": 0,
            "urls": [],
            "message": "❌ Không tìm thấy file video hoặc ảnh để tải trong bài đăng này.",
        })

    type_vn = "video HD" if media_type == "video" else ("Live Photo" if media_type == "live_photo" else "ảnh")
    q_suffix = f" ({quality_label})" if quality_label else ""
    return JSONResponse({
        "success": True,
        "platform": platform,
        "media_type": media_type,
        "title": title,
        "quality": quality_label,
        "count": len(media_urls),
        "urls": media_urls,
        "first_url": media_urls[0],
        "message": f"✅ Đã lưu {len(media_urls)} {type_vn}{q_suffix} vào Thư viện ảnh!",
    })


@app.get("/api/ios/media/{token_filename}")
async def ios_media_download(token_filename: str):
    """Serve lossless iOS Photos-compatible MP4 (avc1/hvc1 + faststart) or crisp JPEG by token."""
    token = token_filename.split(".", 1)[0]
    entry = IOS_MEDIA_CACHE.get(token)
    if not entry:
        raise HTTPException(status_code=404, detail="Liên kết tải tạm đã hết hạn, vui lòng chạy lại Phím tắt.")

    headers = get_cdn_headers(entry["cdn_url"], entry["platform"])
    raw_bytes = await asyncio.to_thread(fetch_bytes_with_fallback, entry["cdn_url"], headers)
    if not raw_bytes:
        raise HTTPException(status_code=502, detail="Không thể tải dữ liệu từ máy chủ nguồn CDN.")

    if entry["kind"] == "video":
        out_bytes = await asyncio.to_thread(ensure_compatible_mp4, raw_bytes)
        media_type = "video/mp4"
        safe_name = entry["filename"] if entry["filename"].lower().endswith(".mp4") else entry["filename"] + ".mp4"
    else:
        out_bytes = await asyncio.to_thread(ensure_jpeg, raw_bytes)
        media_type = "image/jpeg"
        safe_name = entry["filename"] if entry["filename"].lower().endswith((".jpg", ".jpeg")) else entry["filename"] + ".jpg"

    encoded_name = quote(safe_name)
    return Response(
        content=out_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            "Content-Length": str(len(out_bytes)),
            "Cache-Control": "no-store",
        },
    )


@app.api_route("/api/ios/direct", methods=["GET", "POST"])
async def ios_direct_download(request: Request, url: Optional[str] = Query(default=None)):
    """1-step endpoint returning the primary video/image binary directly (ideal for ultra-short Shortcuts)."""
    raw_url, _ = await _extract_url_param_from_request(request, url)
    if not raw_url:
        raise HTTPException(status_code=400, detail="Thiếu tham số url.")

    result = await extractor_instance.extract(raw_url)
    if not result.get("success") or not result.get("data"):
        raise HTTPException(status_code=400, detail=result.get("error") or "Không thể phân tích link.")

    data = result["data"]
    platform = data.get("platform", "douyin")
    title = data.get("title") or f"{platform}_{data.get('id', 'media')}"

    target_url = ""
    kind = "video"
    if data.get("video") and data["video"].get("url"):
        target_url = data["video"]["url"]
        kind = "video"
    elif data.get("images"):
        first = data["images"][0]
        if first.get("is_live_photo") and first.get("live_video_url"):
            target_url = first["live_video_url"]
            kind = "video"
        elif first.get("image_url"):
            target_url = first["image_url"]
            kind = "image"

    if not target_url:
        raise HTTPException(status_code=404, detail="Không tìm thấy media để tải.")

    headers = get_cdn_headers(target_url, platform)
    raw_bytes = await asyncio.to_thread(fetch_bytes_with_fallback, target_url, headers)
    if not raw_bytes:
        raise HTTPException(status_code=502, detail="Không thể tải file từ CDN.")

    if kind == "video":
        out_bytes = await asyncio.to_thread(ensure_compatible_mp4, raw_bytes)
        media_type = "video/mp4"
        safe_name = sanitize_filename(f"{platform}_{title}.mp4")
    else:
        out_bytes = await asyncio.to_thread(ensure_jpeg, raw_bytes)
        media_type = "image/jpeg"
        safe_name = sanitize_filename(f"{platform}_{title}.jpg")

    return Response(
        content=out_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe_name)}",
            "Content-Length": str(len(out_bytes)),
            "Cache-Control": "no-store",
        },
    )


@app.get("/ios", response_class=HTMLResponse)
async def serve_ios_page():
    ios_file = STATIC_DIR / "ios.html"
    if ios_file.exists():
        return HTMLResponse(
            content=ios_file.read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
        )
    return HTMLResponse("<h2>Trang cài đặt Phím tắt iPhone đang được khởi tạo...</h2>")

# Static files
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

@app.get("/", response_class=HTMLResponse)
async def serve_index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return HTMLResponse(
            content=index_file.read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
        )
    return HTMLResponse("<h2>TikTok & Douyin Media Studio đang khởi động...</h2>")

def ensure_port_free(port: int = 8000) -> None:
    """Free the target TCP port on Windows (including HTTP.sys / HttpListener processes)."""
    if sys.platform != "win32":
        return
    my_pid = os.getpid()
    pids_to_kill = set()

    # 1. Check Windows HTTP.sys request queues (causes 'HTTP Error 400. The request hostname is invalid.')
    try:
        out = subprocess.check_output(
            ["netsh", "http", "show", "servicestate", "view=requestq"],
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        blocks = out.split("Request queue name:")
        for block in blocks:
            if f":{port}/" in block.upper():
                for m in re.finditer(r"ID:\s*(\d+),\s*image:", block):
                    pid = int(m.group(1))
                    if pid not in (0, 4, my_pid):
                        pids_to_kill.add(pid)
    except Exception:
        pass

    # 2. Check standard TCP listeners via netstat
    try:
        out = subprocess.check_output(
            ["netstat", "-ano"],
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        for line in out.splitlines():
            if "LISTENING" in line and f":{port} " in line:
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pid = int(parts[-1])
                    if pid not in (0, 4, my_pid):
                        pids_to_kill.add(pid)
    except Exception:
        pass

    for pid in pids_to_kill:
        try:
            print(f"[Startup] Đang giải phóng cổng {port} (dừng tiến trình xung đột PID {pid})...")
            subprocess.run(
                ["taskkill", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


if __name__ == "__main__":
    listen_port = int(os.environ.get("PORT", "8000"))
    ensure_port_free(listen_port)
    print(f"TikTok & Douyin Media Studio listening on http://127.0.0.1:{listen_port}")
    uvicorn.run("app:app", host="0.0.0.0", port=listen_port, reload=False)
