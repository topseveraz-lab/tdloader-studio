// TikTok & Douyin Media Studio - Frontend Logic
document.addEventListener("DOMContentLoaded", () => {
  const urlInput = document.getElementById("urlInput");
  const btnParse = document.getElementById("btnParse");
  const btnPaste = document.getElementById("btnPaste");
  const btnClear = document.getElementById("btnClear");
  const parseSpinner = document.getElementById("parseSpinner");
  const parseBtnText = document.getElementById("parseBtnText");
  const resultContainer = document.getElementById("resultContainer");
  const toast = document.getElementById("toast");

  let currentMediaData = null;

  // Toggle clear button
  urlInput.addEventListener("input", () => {
    btnClear.style.display = urlInput.value ? "block" : "none";
  });

  btnClear.addEventListener("click", () => {
    urlInput.value = "";
    btnClear.style.display = "none";
    urlInput.focus();
  });

  // Paste from clipboard
  btnPaste.addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (text) {
        urlInput.value = text;
        btnClear.style.display = "block";
        showToast("Đã dán liên kết từ clipboard!", "info");
        handleParse();
      }
    } catch (err) {
      showToast("Vui lòng cấp quyền đọc clipboard hoặc dùng phím Ctrl + V.", "warning");
    }
  });

  // Enter to parse
  urlInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      handleParse();
    }
  });

  btnParse.addEventListener("click", handleParse);

  function extractUrlFromText(text) {
    if (!text) return null;
    text = text.trim();
    // 1. Standard http(s) URL matching until space or bracket/punctuation
    const m = text.match(/https?:\/\/[^\s，,。\(\)\[\]"\'<>]+/i);
    if (m) return m[0].replace(/[，,。！？\s\)\]\}"']+$/, '');
    // 2. Short link without protocol
    const m2 = text.match(/(?:v\.douyin\.com|vt\.tiktok\.com|vm\.tiktok\.com|www\.tiktok\.com|www\.douyin\.com)\/[^\s，,。\(\)\[\]"\'<>]+/i);
    if (m2) return "https://" + m2[0].replace(/[，,。！？\s\)\]\}"']+$/, '');
    // 3. Raw digit ID (15 to 21 digits)
    const m3 = text.match(/\b(\d{15,21})\b/);
    if (m3) return "https://www.douyin.com/video/" + m3[1];
    return null;
  }

  async function handleParse() {
    const rawVal = urlInput.value.trim();
    if (!rawVal) {
      showToast("Vui lòng nhập hoặc dán link TikTok / Douyin!", "warning");
      urlInput.focus();
      return;
    }

    const detectedUrl = extractUrlFromText(rawVal);
    if (!detectedUrl) {
      showToast("⚠️ Không tìm thấy liên kết hợp lệ trong văn bản. Hãy bấm 'Chia sẻ' -> 'Sao chép liên kết' trong TikTok/Douyin rồi dán lại nhé!", "warning");
      urlInput.focus();
      return;
    }

    setLoading(true);
    resultContainer.style.display = "none";

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 35000);

    try {
      const res = await fetch("/api/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: rawVal }),
        signal: controller.signal
      });

      clearTimeout(timeoutId);
      const json = await res.json();
      if (!res.ok || !json.success) {
        throw new Error(json.error || json.detail || "Không thể phân tích link này.");
      }

      currentMediaData = json.data;
      renderResult(json.data);
      resultContainer.style.display = "block";
      resultContainer.scrollIntoView({ behavior: "smooth", block: "start" });
      showToast("Lấy thông tin thành công!", "success");
    } catch (err) {
      clearTimeout(timeoutId);
      if (err.name === 'AbortError') {
        showToast("Quá thời gian phản hồi (35s). Máy chủ TikTok/Douyin phản hồi chậm, vui lòng thử lại!", "danger");
      } else {
        showToast(err.message, "danger");
      }
    } finally {
      setLoading(false);
    }
  }

  function setLoading(loading) {
    if (loading) {
      btnParse.disabled = true;
      parseSpinner.style.display = "inline-block";
      parseBtnText.textContent = "Đang phân tích...";
    } else {
      btnParse.disabled = false;
      parseSpinner.style.display = "none";
      parseBtnText.textContent = "Tải Ngay";
    }
  }

  function renderResult(data) {
    // 1. Author and Platform
    const authorAvatar = document.getElementById("authorAvatar");
    const authorName = document.getElementById("authorName");
    const authorHandle = document.getElementById("authorHandle");
    const platformBadge = document.getElementById("platformBadge");
    const mediaTypeBadge = document.getElementById("mediaTypeBadge");

    authorAvatar.src = data.author.avatar || "https://images.unsplash.com/photo-1535713875002-d1d0cf377fde?w=100&h=100&fit=crop";
    authorName.textContent = data.author.nickname || "Creator";
    authorHandle.textContent = data.author.unique_id ? `@${data.author.unique_id}` : (data.author.uid ? `ID: ${data.author.uid}` : "");

    platformBadge.className = `platform-badge badge-${data.platform}`;
    platformBadge.textContent = data.platform === "douyin" ? "Douyin (抖音)" : "TikTok";

    // Media type badge
    if (data.media_type === "live_photo" || data.has_live_photo) {
      mediaTypeBadge.className = "media-type-badge badge-live-photo";
      mediaTypeBadge.innerHTML = `<span class="live-indicator"></span> Live Photo (${data.images.length} ảnh động)`;
    } else if (data.media_type === "image" || (data.images && data.images.length > 0)) {
      mediaTypeBadge.className = "media-type-badge badge-album";
      mediaTypeBadge.innerHTML = `🖼️ Bộ sưu tập (${data.images.length} ảnh)`;
    } else {
      mediaTypeBadge.className = "media-type-badge badge-video";
      const v = data.video || {};
      const resStr = (v.width && v.height) ? `${v.width}x${v.height}` : "";
      const fpsStr = v.fps ? `${v.fps}fps` : "";
      const sizeStr = v.data_size ? `${(v.data_size / (1024 * 1024)).toFixed(1)} MB` : "";
      const qLabel = v.quality_label || "HD";
      const metaParts = [qLabel, resStr, fpsStr, sizeStr].filter(Boolean).join(" • ");
      mediaTypeBadge.innerHTML = `🎬 Video Không Logo (${metaParts})`;
    }

    // 2. Caption
    const captionText = document.getElementById("captionText");
    captionText.textContent = data.title || "Không có chú thích";

    // Copy caption button
    const btnCopyCaption = document.getElementById("btnCopyCaption");
    btnCopyCaption.onclick = () => {
      navigator.clipboard.writeText(data.title || "");
      showToast("Đã sao chép caption!", "success");
    };

    // 3. Stats
    const statLikes = document.getElementById("statLikes");
    const statComments = document.getElementById("statComments");
    const statShares = document.getElementById("statShares");
    statLikes.textContent = formatNumber(data.statistics.likes);
    statComments.textContent = formatNumber(data.statistics.comments);
    statShares.textContent = formatNumber(data.statistics.shares);

    // 4. Media Section: Video or Album/Live Photo
    const videoSection = document.getElementById("videoSection");
    const gallerySection = document.getElementById("gallerySection");
    const masterActions = document.getElementById("masterActions");

    if (data.has_live_photo || data.media_type === "live_photo" || (data.images && data.images.length > 0)) {
      videoSection.style.display = "none";
      gallerySection.style.display = "block";
      renderGallery(data);
    } else if (data.video && data.video.url) {
      videoSection.style.display = "block";
      gallerySection.style.display = "none";
      renderVideo(data);
    }

    // 5. Audio Section
    const audioSection = document.getElementById("audioSection");
    if (data.music && data.music.url) {
      audioSection.style.display = "flex";
      document.getElementById("audioTitle").textContent = data.music.title || "Âm thanh gốc";
      document.getElementById("audioAuthor").textContent = data.music.author || data.author.nickname;
      const btnDownloadAudio = document.getElementById("btnDownloadAudio");
      btnDownloadAudio.href = `/api/download?url=${encodeURIComponent(data.music.url)}&filename=${encodeURIComponent(data.title + "_audio.mp3")}&platform=${data.platform}`;
    } else {
      audioSection.style.display = "none";
    }

    // Render Master Action Bar
    renderMasterActions(data);
  }

  function renderVideo(data) {
    const videoPlayer = document.getElementById("videoPlayer");
    const primarySrc = `/api/download?url=${encodeURIComponent(data.video.url)}&platform=${data.platform}&inline=1`;
    const fallbackSrc = data.video.preview_url
      ? `/api/download?url=${encodeURIComponent(data.video.preview_url)}&platform=${data.platform}&inline=1`
      : primarySrc;
    videoPlayer.onerror = () => {
      if (videoPlayer.src && !videoPlayer.src.includes(encodeURIComponent(data.video.preview_url || ""))) {
        videoPlayer.src = fallbackSrc;
      }
    };
    videoPlayer.src = primarySrc;
    if (data.video.cover) {
      videoPlayer.poster = data.video.cover;
    }
  }

  function renderGallery(data) {
    const galleryGrid = document.getElementById("galleryGrid");
    galleryGrid.innerHTML = "";

    data.images.forEach((img, idx) => {
      const itemEl = document.createElement("div");
      itemEl.className = "gallery-item";

      const isLive = img.is_live_photo && img.live_video_url;
      const imgProxyUrl = `/api/download?url=${encodeURIComponent(img.image_url)}&platform=${data.platform}`;
      const videoProxyUrl = isLive ? `/api/download?url=${encodeURIComponent(img.live_video_url)}&platform=${data.platform}&inline=1` : "";

      itemEl.innerHTML = `
        <div class="gallery-media-container" id="mediaContainer_${idx}">
          ${isLive ? `<span class="gallery-badge-live"><span class="live-indicator"></span> LIVE</span>` : ""}
          <img src="${imgProxyUrl}" class="gallery-img" id="img_${idx}" alt="Ảnh ${idx + 1}" loading="lazy" />
          ${isLive ? `
            <video src="${videoProxyUrl}" class="gallery-video" id="video_${idx}" loop muted playsinline></video>
            <button class="btn-toggle-live" id="btnLive_${idx}" title="Xem chuyển động Live Photo">
              ▶ Phát Live
            </button>
          ` : ""}
        </div>
        <div class="gallery-item-footer">
          <span class="item-index-label">Ảnh #${idx + 1} ${isLive ? "(Live Photo)" : ""}</span>
          <div class="gallery-action-btns">
            <a href="/api/download?url=${encodeURIComponent(img.image_url)}&filename=${encodeURIComponent(data.title + `_anh_${idx + 1}.jpg`)}&platform=${data.platform}" class="btn-item-download" title="Tải ảnh tĩnh HD">
              📥 Ảnh JPG
            </a>
            ${isLive ? `
              <a href="/api/download?url=${encodeURIComponent(img.live_video_url)}&filename=${encodeURIComponent(data.title + `_live_${idx + 1}.mp4`)}&platform=${data.platform}" class="btn-item-download" style="background: var(--douyin-coral); color: #fff;" title="Tải video động">
                🎬 Video Live
              </a>
              <button class="btn-item-download" id="btnExportLive_${idx}" style="background: linear-gradient(135deg, #007aff 0%, #0051ba 100%); color: #fff;" title="Xuất cặp JPG + MOV chuẩn Apple Live Photo để AirDrop hoặc 3uTools vào iPhone">
                📱 Live Photo
              </button>
            ` : ""}
          </div>
        </div>
      `;

      galleryGrid.appendChild(itemEl);

      // Handle Live Photo interactive preview & export
      if (isLive) {
        const btnToggle = itemEl.querySelector(`#btnLive_${idx}`);
        const videoEl = itemEl.querySelector(`#video_${idx}`);
        const imgEl = itemEl.querySelector(`#img_${idx}`);
        const btnExportLive = itemEl.querySelector(`#btnExportLive_${idx}`);
        let isPlaying = false;

        btnToggle.addEventListener("click", () => {
          if (!isPlaying) {
            imgEl.style.display = "none";
            videoEl.style.display = "block";
            videoEl.play();
            btnToggle.innerHTML = "⏸ Tạm dừng";
            isPlaying = true;
          } else {
            videoEl.pause();
            videoEl.style.display = "none";
            imgEl.style.display = "block";
            btnToggle.innerHTML = "▶ Phát Live";
            isPlaying = false;
          }
        });

        if (btnExportLive) {
          btnExportLive.addEventListener("click", () => exportAppleLivePhoto(data, idx));
        }
      }
    });
  }

  function renderMasterActions(data) {
    const masterActions = document.getElementById("masterActions");
    masterActions.innerHTML = "";

    const group = document.createElement("div");
    group.className = "master-action-group";

    if (data.images && data.images.length > 0) {
      if (data.has_live_photo) {
        // Export Apple Live Photo Package for iPhone (.ZIP)
        const btnAppleLiveZip = document.createElement("button");
        btnAppleLiveZip.className = "btn-action-primary";
        btnAppleLiveZip.style.background = "linear-gradient(135deg, #007aff 0%, #0a84ff 100%)";
        btnAppleLiveZip.innerHTML = `📱 Xuất Chuẩn Live Photo iPhone (.ZIP)`;
        btnAppleLiveZip.title = "Đóng gói toàn bộ cặp file .JPG + .MOV chuẩn Apple có gắn UUID để nạp vào iPhone qua AirDrop / 3uTools";
        btnAppleLiveZip.onclick = () => exportAppleLivePhoto(data, null);
        group.appendChild(btnAppleLiveZip);

        // Download All ZIP (JPG + MP4)
        const btnDownloadZip = document.createElement("button");
        btnDownloadZip.className = "btn-action-primary";
        btnDownloadZip.innerHTML = `📦 Tải Tất Cả dạng ZIP (Ảnh + Video Live)`;
        btnDownloadZip.onclick = () => downloadMediaAsZip(data, false);
        group.appendChild(btnDownloadZip);

        // Download ONLY Live MP4 Videos as ZIP
        const btnLiveOnlyZip = document.createElement("button");
        btnLiveOnlyZip.className = "btn-action-primary";
        btnLiveOnlyZip.style.background = "linear-gradient(135deg, #fe2c55 0%, #ff0050 100%)";
        btnLiveOnlyZip.innerHTML = `🎬 Tải riêng Tất Cả Video Live (.MP4 ZIP)`;
        btnLiveOnlyZip.onclick = () => downloadMediaAsZip(data, true);
        group.appendChild(btnLiveOnlyZip);
      } else {
        // Download All ZIP
        const btnDownloadZip = document.createElement("button");
        btnDownloadZip.className = "btn-action-primary";
        btnDownloadZip.innerHTML = `📦 Tải Tất Cả dạng File ZIP (${data.images.length} ảnh)`;
        btnDownloadZip.onclick = () => downloadMediaAsZip(data, false);
        group.appendChild(btnDownloadZip);
      }

      // Save all to local PC
      const btnSaveLocalAll = document.createElement("button");
      btnSaveLocalAll.className = "btn-action-secondary";
      btnSaveLocalAll.innerHTML = `💾 Lưu tất cả vào Thư mục Máy tính`;
      btnSaveLocalAll.onclick = () => {
        const items = [];
        data.images.forEach((img, i) => {
          items.push({
            url: img.image_url,
            filename: `${data.title}_anh_${i + 1}.jpg`,
            type: "image"
          });
          if (img.is_live_photo && img.live_video_url) {
            items.push({
              url: img.live_video_url,
              filename: `${data.title}_live_${i + 1}.mp4`,
              type: "live_video"
            });
          }
        });
        saveMediaToPC(data, items);
      };
      group.appendChild(btnSaveLocalAll);

    } else if (data.media_type === "video" && data.video) {
      // Primary Download Video Button (1080p/2K/4K H.264 MP4 compatible with all devices)
      const btnDownloadVideo = document.createElement("a");
      btnDownloadVideo.className = "btn-action-primary";
      btnDownloadVideo.href = `/api/download?url=${encodeURIComponent(data.video.url)}&filename=${encodeURIComponent(data.title + ".mp4")}&platform=${data.platform}`;
      const sizeBadge = data.video.data_size ? ` • ${(data.video.data_size / (1024 * 1024)).toFixed(1)} MB` : "";
      const resBadge = (data.video.width && data.video.height) ? ` ${data.video.width}x${data.video.height}` : "";
      btnDownloadVideo.innerHTML = `📥 Tải Video ${data.video.quality_label || "Full HD"} Chuẩn MP4 (${resBadge.trim()}${sizeBadge})`;
      group.appendChild(btnDownloadVideo);

      // Optional Raw Master HEVC/MOV button if available
      if (data.video.raw_master_url && data.video.raw_master_url !== data.video.url) {
        const btnRawMaster = document.createElement("a");
        btnRawMaster.className = "btn-action-secondary";
        btnRawMaster.href = `/api/download?url=${encodeURIComponent(data.video.raw_master_url)}&filename=${encodeURIComponent(data.title + "_RAW_HEVC.mp4")}&platform=${data.platform}`;
        const rawSizeBadge = data.video.raw_master_size ? ` (${(data.video.raw_master_size / (1024 * 1024)).toFixed(1)} MB)` : "";
        btnRawMaster.title = "File gốc Raw HEVC/MOV dung lượng lớn (cần trình phát hỗ trợ H.265/HEVC như VLC hoặc iPhone)";
        btnRawMaster.innerHTML = `🎞️ Bản Raw HEVC${rawSizeBadge}`;
        group.appendChild(btnRawMaster);
      }

      // Save to local PC
      const btnSaveLocal = document.createElement("button");
      btnSaveLocal.className = "btn-action-secondary";
      btnSaveLocal.innerHTML = `💾 Lưu vào Thư mục Máy tính`;
      btnSaveLocal.onclick = () => saveMediaToPC(data, [
        { url: data.video.url, filename: `${data.title}.mp4`, type: "video" }
      ]);
      group.appendChild(btnSaveLocal);
    }

    // Open Explorer Folder button
    const btnOpenFolder = document.createElement("button");
    btnOpenFolder.className = "btn-action-secondary";
    btnOpenFolder.innerHTML = `📂 Mở Thư Mục Downloads`;
    btnOpenFolder.onclick = () => openLocalFolder();
    group.appendChild(btnOpenFolder);

    masterActions.appendChild(group);
  }

  async function downloadMediaAsZip(data, onlyLiveVideos = false) {
    showToast(onlyLiveVideos ? "Đang nén toàn bộ Video Live vào file ZIP..." : "Đang nén file ZIP, vui lòng đợi...", "info");
    const items = [];
    data.images.forEach((img, i) => {
      if (!onlyLiveVideos && img.image_url) {
        items.push({
          url: img.image_url,
          filename: `${data.title}_anh_${i + 1}.jpg`
        });
      }
      if (img.is_live_photo && img.live_video_url) {
        items.push({
          url: img.live_video_url,
          filename: `${data.title}_live_${i + 1}.mp4`
        });
      }
    });

    if (items.length === 0) {
      showToast("Không tìm thấy tệp để nén ZIP!", "warning");
      return;
    }

    try {
      const resp = await fetch("/api/download_zip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: onlyLiveVideos ? `${data.title}_video_live` : data.title,
          platform: data.platform,
          items: items
        })
      });

      if (!resp.ok) throw new Error("Lỗi khi tạo file ZIP.");
      const blob = await resp.blob();
      const blobUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = blobUrl;
      const zipSuffix = onlyLiveVideos ? "_live_mp4.zip" : ".zip";
      a.download = `${data.platform}_${data.title}${zipSuffix}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(blobUrl);
      showToast("Tải file ZIP thành công!", "success");
    } catch (err) {
      showToast("Lỗi khi tải file ZIP: " + err.message, "danger");
    }
  }

  async function exportAppleLivePhoto(data, specificIndex = null) {
    const items = [];
    if (specificIndex !== null) {
      const img = data.images[specificIndex];
      if (img && img.is_live_photo && img.live_video_url) {
        items.push({
          image_url: img.image_url,
          live_video_url: img.live_video_url,
          index: specificIndex + 1
        });
      }
    } else {
      data.images.forEach((img, idx) => {
        if (img.is_live_photo && img.live_video_url) {
          items.push({
            image_url: img.image_url,
            live_video_url: img.live_video_url,
            index: idx + 1
          });
        }
      });
    }

    if (items.length === 0) {
      showToast("Không tìm thấy Live Photo nào để xuất!", "warning");
      return;
    }

    showToast("Đang tạo gói Live Photo chuẩn Apple (.JPG + .MOV + UUID)...", "info");

    try {
      const resp = await fetch("/api/export_apple_live_photo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          platform: data.platform,
          items: items
        })
      });

      if (!resp.ok) throw new Error("Lỗi khi tạo gói Live Photo từ máy chủ.");
      const blob = await resp.blob();
      const blobUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = blobUrl;
      const singleSuffix = specificIndex !== null ? `_anh_${specificIndex + 1}` : "";
      a.download = `[Apple_LivePhoto]_${data.title}${singleSuffix}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(blobUrl);
      showToast("Xuất Live Photo thành công! Xem file hướng dẫn bên trong ZIP để cài vào iPhone.", "success");
    } catch (err) {
      showToast("Lỗi khi xuất Live Photo: " + err.message, "danger");
    }
  }

  async function saveMediaToPC(data, items) {
    showToast("Đang tải và lưu vào thư mục máy tính...", "info");
    try {
      const resp = await fetch("/api/save_local", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          platform: data.platform,
          items: items
        })
      });

      const res = await resp.json();
      if (res.success) {
        showToast(`Đã lưu thành công ${res.saved_count} file vào thư mục downloads!`, "success");
      } else {
        throw new Error(res.error || "Không thể lưu.");
      }
    } catch (err) {
      showToast("Lỗi lưu file: " + err.message, "danger");
    }
  }

  async function openLocalFolder(folderPath = null) {
    try {
      const q = folderPath ? `?folder_path=${encodeURIComponent(folderPath)}` : "";
      const res = await fetch(`/api/open_folder${q}`);
      const json = await res.json();
      if (json.success) {
        showToast("Đã mở thư mục downloads trong Windows Explorer!", "success");
      } else {
        showToast("Không thể mở thư mục: " + json.error, "warning");
      }
    } catch (err) {
      showToast("Lỗi khi mở thư mục: " + err.message, "danger");
    }
  }

  // History Modal
  const btnOpenHistory = document.getElementById("btnOpenHistory");
  const historyModal = document.getElementById("historyModal");
  const btnCloseHistory = document.getElementById("btnCloseHistory");
  const historyList = document.getElementById("historyList");

  if (btnOpenHistory) {
    btnOpenHistory.addEventListener("click", async () => {
      historyModal.style.display = "flex";
      historyList.innerHTML = "<p style='color: var(--text-muted);'>Đang tải lịch sử...</p>";
      try {
        const resp = await fetch("/api/history");
        const json = await resp.json();
        const list = json.history || [];
        if (list.length === 0) {
          historyList.innerHTML = "<p style='color: var(--text-muted); text-align: center; padding: 20px;'>Chưa có lịch sử tải về nào.</p>";
          return;
        }
        historyList.innerHTML = "";
        list.forEach(item => {
          const el = document.createElement("div");
          el.className = "history-item";
          el.innerHTML = `
            <div>
              <div style="font-weight: 700; font-size: 0.9rem;">${item.title}</div>
              <div style="font-size: 0.75rem; color: var(--text-muted);">
                Nền tảng: <span style="text-transform: uppercase;">${item.platform}</span> • ${item.files_count} file
              </div>
            </div>
            <button class="btn-secondary" style="padding: 6px 12px; font-size: 0.8rem;" onclick="openLocalFolder('${item.folder.replace(/\\/g, '/')}')">
              📂 Mở
            </button>
          `;
          historyList.appendChild(el);
        });
      } catch (err) {
        historyList.innerHTML = "<p style='color: var(--danger);'>Không thể tải lịch sử.</p>";
      }
    });
  }

  if (btnCloseHistory) {
    btnCloseHistory.addEventListener("click", () => {
      historyModal.style.display = "none";
    });
  }

  window.addEventListener("click", (e) => {
    if (e.target === historyModal) {
      historyModal.style.display = "none";
    }
  });

  window.openLocalFolder = openLocalFolder;

  // Header Open Downloads Folder Button
  const btnHeaderFolder = document.getElementById("btnHeaderFolder");
  if (btnHeaderFolder) {
    btnHeaderFolder.addEventListener("click", (e) => {
      e.preventDefault();
      openLocalFolder();
    });
  }

  // Toast Function
  let toastTimer = null;
  function showToast(message, type = "info") {
    clearTimeout(toastTimer);
    toast.textContent = message;
    if (type === "success") {
      toast.style.borderColor = "var(--success)";
      toast.style.boxShadow = "0 10px 25px rgba(0,0,0,0.5), 0 0 20px rgba(16, 185, 129, 0.3)";
    } else if (type === "danger") {
      toast.style.borderColor = "var(--danger)";
      toast.style.boxShadow = "0 10px 25px rgba(0,0,0,0.5), 0 0 20px rgba(239, 68, 68, 0.3)";
    } else if (type === "warning") {
      toast.style.borderColor = "var(--warning)";
      toast.style.boxShadow = "0 10px 25px rgba(0,0,0,0.5), 0 0 20px rgba(245, 158, 11, 0.3)";
    } else {
      toast.style.borderColor = "var(--tiktok-cyan)";
      toast.style.boxShadow = "0 10px 25px rgba(0,0,0,0.5), var(--shadow-glow-cyan)";
    }
    toast.style.display = "block";
    toastTimer = setTimeout(() => {
      toast.style.display = "none";
    }, 3500);
  }

  function formatNumber(num) {
    if (!num) return "0";
    if (num >= 1000000) return (num / 1000000).toFixed(1) + "M";
    if (num >= 1000) return (num / 1000).toFixed(1) + "K";
    return num.toString();
  }
});
