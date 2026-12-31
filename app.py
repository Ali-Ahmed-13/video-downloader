"""موقع تحميل فيديوهات — نسخة Streamlit (مجانية على Streamlit Community Cloud).

الملف بيتنزّل على السيرفر الأول، وبعدين المتصفح بياخده على طول عن طريق زرار
تحميل بيتضغط لوحده. مفيش خطوة «احفظ» تانية.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st
import streamlit.components.v1 as components

BASE = Path(__file__).resolve().parent
# بلوجن yt-dlp اللي بيخليه يطلب PO token من الخدمة اللي تحت.
# لازم يتحط في المسار قبل ما نستورد yt-dlp نفسه.
sys.path.insert(0, str(BASE / "pot-plugin"))

import yt_dlp  # noqa: E402
STATIC_DIR = BASE / "static"
DL_DIR = STATIC_DIR / "dl"
DL_DIR.mkdir(parents=True, exist_ok=True)

MAX_DURATION = int(os.environ.get("MAX_DURATION_SECONDS", "14400"))
STATIC_LIMIT_MB = 180   # فوق كده استضافة Streamlit مش بتخدم الملف من مجلد static
POT_PORT = 4416
POT_FETCH = os.environ.get("POT_FETCH", "always")

FORMATS = {
    "mp4": "MP4 — فيديو",
    "mp3": "MP3 — صوت",
    "m4a": "M4A — صوت",
    "opus": "Opus — صوت",
}
AUDIO_FORMATS = {"mp3", "m4a", "opus"}

st.set_page_config(page_title="تحميل فيديوهات", page_icon="🎬", layout="centered")
st.markdown(
    """
    <style>
      html, body, [class*="css"] { direction: rtl; text-align: right; }
      .stButton>button, .stDownloadButton>button { width: 100%; }
      .big { font-size: 26px; font-weight: 700; margin: 0; }
      .sub { color: #6b7280; margin: 0 0 12px; }
      code { direction: ltr; display: inline-block; }
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------- PO token
def _port_open() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", POT_PORT), timeout=1):
            return True
    except OSError:
        return False


BOOT_MARK = Path("/tmp/pot_bootstrapping")
READY_MARK = Path("/tmp/pot_ready")


def _start_pot_process(pot_dir: Path) -> bool:
    node = shutil.which("node") or "/usr/local/bin/node"
    if not Path(node).exists():
        return False
    try:
        subprocess.Popen(
            [node, str(pot_dir / "build" / "main.js"), "--host", "127.0.0.1", "--port", str(POT_PORT)],
            cwd=str(pot_dir),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


def _bootstrap() -> None:
    """ينزّل مكتبات خدمة الـ PO token (مرة واحدة) ويشغّلها في الخلفية."""
    pot_dir = BASE / "pot"
    try:
        if not (pot_dir / "node_modules").exists():
            subprocess.run(
                ["npm", "ci", "--omit=dev", "--no-audit", "--no-fund"],
                cwd=str(pot_dir), capture_output=True, timeout=900,
            )
        if (pot_dir / "node_modules").exists() and _start_pot_process(pot_dir):
            for _ in range(60):
                if _port_open():
                    READY_MARK.write_text("1")
                    return
                time.sleep(1)
    finally:
        BOOT_MARK.unlink(missing_ok=True)


def ensure_pot() -> str:
    """بيرجّع حالة خدمة الـ PO token، وبيشغّلها في الخلفية لو مش شغالة."""
    if _port_open():
        return "شغالة"
    pot_dir = BASE / "pot"
    if not (pot_dir / "build" / "main.js").exists():
        return "مش موجودة"
    if not (shutil.which("node") or Path("/usr/local/bin/node").exists()):
        return "node مش متاح"
    if not BOOT_MARK.exists():
        BOOT_MARK.write_text("1")
        threading.Thread(target=_bootstrap, daemon=True).start()
    return "بتتجهز في الخلفية"


POT_STATE = ensure_pot()


def pot_fetch_mode() -> str:
    return POT_FETCH if _port_open() else "never"


# --------------------------------------------------------------- helpers
def err_text(exc: Exception) -> str:
    low = str(exc).lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return "يوتيوب رفض الطلب (بيتحقق إن مش بوت). جرب تاني بعد دقيقة، ولو كرر قولي."
    if "403" in low or "forbidden" in low:
        return "يوتيوب رفض تحميل الفيديو ده من السيرفر (403). استنى دقيقة وجرب تاني."
    if "429" in low or "too many requests" in low:
        return "الموقع رافض طلبات كتير. استنى دقيقة وجرب تاني."
    if "private video" in low or "login required" in low or "registered users" in low:
        return "الفيديو ده خاص أو محتاج تسجيل دخول."
    if "unsupported url" in low or "unable to download webpage" in low or "404" in low:
        return "اللينك ده مش فيه فيديو، أو الصفحة مش موجودة. جرب لينك يوتيوب أو انستجرام أو فيسبوك."
    if "ffmpeg" in low or "postprocessing" in low or "conversion failed" in low:
        return "مقدرتش أقطّع الجزء ده من الفيديو. جرب جزء تاني أو جودة أقل."
    if "requested format is not available" in low:
        return "الصيغة أو الجودة دي مش متاحة للفيديو ده. جرب اختيار تاني."
    if "video unavailable" in low:
        return "الفيديو مش متاح (اتشال أو متقفل في بلدك)."
    if "is live" in low:
        return "البث المباشر مش هينفع يتحمل وهو شغال."
    if "file is larger" in low or "no space" in low:
        return "الفيديو كبير أوي على مساحة السيرفر. جرب جزء منه."
    return "حصلت مشكلة وأنا بنزّل الفيديو. جرب تاني."


def check_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise ValueError("حط لينك الفيديو الأول.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("اللينك مش صح. لازم يبدأ بـ https://")
    return url


def base_opts() -> dict:
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 3,
        "socket_timeout": 30,
        "extractor_args": {"youtube": {"fetch_pot": [pot_fetch_mode()]}},
        "js_runtimes": {"node": {}},
        "http_headers": {"Accept-Language": "ar,en;q=0.8"},
    }


def fmt_for(quality: str, site: str = "", fmt: str = "mp4") -> str:
    if fmt in AUDIO_FORMATS:
        if fmt == "m4a":
            return "bestaudio[ext=m4a]/bestaudio/best"
        return "bestaudio/best"
    if quality in ("best", "", "max"):
        # يوتيوب بيدي الجودات العالية كملفات منفصلة (فيديو+صوت) فبنلمّهم.
        # انستجرام/فيسبوك أحسن ملف واحد جاهز فيه الصوت، وفصلهم بيرجّع فيديو من غير صوت.
        if site and site != "youtube":
            return "b[ext=mp4]/b/bv*+ba"
        return "bv*+ba/b"
    h = int(quality)
    return (
        f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/"
        f"bv*[height<={h}]+ba/"
        f"b[height<={h}]/b"
    )


def audio_postprocessors(fmt: str) -> list[dict]:
    if fmt == "mp3":
        return [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    if fmt == "m4a":
        return [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a", "preferredquality": "192"}]
    if fmt == "opus":
        return [{"key": "FFmpegExtractAudio", "preferredcodec": "opus", "preferredquality": "160"}]
    return []


def parse_time(value) -> float | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if ":" in text:
        parts = text.split(":")
        if len(parts) > 3:
            raise ValueError("صيغة الوقت مش صح.")
        total = 0.0
        for p in parts:
            total = total * 60 + float(p)
        return total
    return float(text)


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name or "video")[:90]


def fmt_time(sec: int) -> str:
    sec = max(0, int(sec or 0))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def hms(h: int, m: int, s: int) -> float:
    return float(h) * 3600 + float(m) * 60 + float(s)


def yt_id(u: str) -> str:
    m = re.search(r"(?:v=|/shorts/|youtu\.be/|/embed/|/live/)([A-Za-z0-9_-]{11})", u or "")
    return m.group(1) if m else ""


def probe_duration(path: Path) -> float | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        return round(float(out), 2)
    except Exception:  # noqa: BLE001
        return None


def cleanup_old() -> None:
    now = time.time()
    for entry in DL_DIR.glob("*"):
        try:
            if entry.is_file() and now - entry.stat().st_mtime > 3600:
                entry.unlink()
        except OSError:
            pass


# --------------------------------------------------------------- UI
st.markdown('<p class="big">تحميل فيديوهات</p>', unsafe_allow_html=True)
st.markdown('<p class="sub">يوتيوب · انستجرام · فيسبوك — من غير إعلانات</p>', unsafe_allow_html=True)

if "info" not in st.session_state:
    st.session_state.info = None
if "ready" not in st.session_state:
    st.session_state.ready = None

url = st.text_input("لينك الفيديو", placeholder="https://www.youtube.com/watch?v=...")

if st.button("جلب", type="primary"):
    st.session_state.ready = None
    try:
        clean = check_url(url)
        with st.spinner("بنجيب معلومات الفيديو..."):
            opts = base_opts()
            opts["skip_download"] = True
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(clean, download=False) or {}
        if data.get("_type") == "playlist":
            entries = [e for e in (data.get("entries") or []) if e]
            if not entries:
                raise ValueError("اللينك ده مفيهوش فيديو.")
            data = entries[0]
        duration = int(data.get("duration") or 0)
        if duration and duration > MAX_DURATION:
            raise ValueError("الفيديو أطول من المسموح. جرب جزء منه.")
        heights = sorted(
            {
                int(f["height"])
                for f in data.get("formats") or []
                if f.get("height") and f.get("vcodec") not in (None, "none")
            },
            reverse=True,
        )
        direct = ""
        for f in data.get("formats") or []:
            if (
                f.get("url")
                and f.get("vcodec") not in (None, "none")
                and f.get("acodec") not in (None, "none")
            ):
                direct = f["url"]
                break
        if not direct:
            direct = data.get("url") or ""
        st.session_state.info = {
            "url": clean,
            "direct": direct,
            "title": data.get("title") or "",
            "thumb": data.get("thumbnail") or "",
            "duration": duration,
            "uploader": data.get("uploader") or "",
            "site": (data.get("extractor_key") or "").lower(),
            "heights": [h for h in heights if h >= 144],
        }
    except Exception as exc:  # noqa: BLE001
        st.session_state.info = None
        st.error(str(exc) if isinstance(exc, ValueError) else err_text(exc))

info = st.session_state.info
if info:
    if info["thumb"]:
        st.image(info["thumb"], use_container_width=True)
    st.subheader(info["title"] or "فيديو")
    bits = [b for b in (fmt_time(info["duration"]) if info["duration"] else "", info["uploader"]) if b]
    if bits:
        st.caption(" · ".join(bits))

    fmt_keys = list(FORMATS)
    fmt = st.selectbox(
        "الصيغة",
        fmt_keys,
        format_func=lambda k: FORMATS[k],
        help="MP4 فيديو كامل بالصوت، والباقي صوت بس.",
    )

    quality = "best"
    if fmt not in AUDIO_FORMATS:
        labels = ["أفضل جودة"] + [f"{h}p" for h in info["heights"]]
        values = ["best"] + [str(h) for h in info["heights"]]
        qi = st.selectbox("الجودة", range(len(labels)), format_func=lambda i: labels[i])
        quality = values[qi]

    mode = st.radio("عايز إيه", ["الفيديو كامل", "جزء منه"], horizontal=True)

    start_t = end_t = None
    if mode == "جزء منه":
        st.markdown("**بداية الجزء**")
        c1, c2, c3 = st.columns(3)
        sh = c1.selectbox("ساعة البداية", range(0, 24), index=0, key="sh")
        sm = c2.selectbox("دقيقة البداية", range(0, 60), index=0, key="sm")
        ss = c3.selectbox("ثانية البداية", range(0, 60), index=0, key="ss")
        st.markdown("**نهاية الجزء**")
        c4, c5, c6 = st.columns(3)
        eh = c4.selectbox("ساعة النهاية", range(0, 24), index=0, key="eh")
        em = c5.selectbox("دقيقة النهاية", range(0, 60), index=1, key="em")
        es = c6.selectbox("ثانية النهاية", range(0, 60), index=0, key="es")
        start_t, end_t = hms(sh, sm, ss), hms(eh, em, es)
        span = max(0.0, end_t - start_t)
        st.caption(
            f"من {fmt_time(int(start_t))} إلى {fmt_time(int(end_t))} — "
            f"المدة {int(span)} ثانية"
        )
        vid = yt_id(info["url"])
        if info.get("site") == "youtube" and vid:
            components.html(
                '<iframe width="100%" height="240" style="border:0;border-radius:10px" '
                f'src="https://www.youtube.com/embed/{vid}?start={int(start_t)}&end={int(end_t)}" '
                'allow="accelerometer; encrypted-media; gyroscope; picture-in-picture" '
                "allowfullscreen></iframe>",
                height=250,
            )
        elif info.get("direct"):
            st.video(info["direct"], start_time=int(start_t))
            st.caption("المعاينة من أول الفيديو — الجزء اللي هينزل هو اللي فوق.")
        else:
            if info.get("thumb"):
                st.image(info["thumb"], use_container_width=True)
            st.caption("معاينة المشغل مش متاحة للموقع ده — دي صورة الفيديو.")

    if st.button("تنزيل", type="primary"):
        st.session_state.ready = None
        cleanup_old()
        try:
            clip = mode == "جزء منه"
            opts = base_opts()
            opts["format"] = fmt_for(quality, info.get("site", ""), fmt)
            tag = uuid.uuid4().hex[:10]
            opts["outtmpl"] = str(DL_DIR / f"{tag}.%(ext)s")
            opts["merge_output_format"] = "mp4"
            opts["concurrent_fragment_downloads"] = 4
            pps = audio_postprocessors(fmt)
            if pps:
                opts["postprocessors"] = pps
            if clip:
                if start_t is None or end_t is None:
                    raise ValueError("حدد وقت البداية والنهاية.")
                dur = info.get("duration") or 0
                if dur and start_t >= dur:
                    raise ValueError(
                        f"البداية ({fmt_time(int(start_t))}) بعد نهاية الفيديو ({fmt_time(dur)})."
                    )
                if dur and end_t > dur:
                    end_t = float(dur)
                if end_t <= start_t:
                    raise ValueError("وقت النهاية لازم يكون بعد البداية.")
                opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(start_t, end_t)])

            def _fetch(o):
                with yt_dlp.YoutubeDL(o) as ydl:
                    meta = ydl.extract_info(info["url"], download=True) or {}
                    fp = Path(ydl.prepare_filename(meta))
                    if not fp.exists():
                        files = sorted(DL_DIR.glob(f"{tag}*"), key=lambda p: p.stat().st_size)
                        if not files:
                            raise ValueError("الملف مش اتكوّن. جرب تاني.")
                        fp = files[-1]
                    return fp

            def _wipe():
                for leftover in DL_DIR.glob(f"{tag}*"):
                    leftover.unlink(missing_ok=True)

            # يوتيوب بيرفض بعض الفيديوهات من IP السيرفر، فبنجرب أكتر من طريقة قبل ما نستسلم.
            attempts = [dict(opts)]
            for client in ("web", "tv_simply", "web_embedded", "ios"):
                alt = dict(opts)
                alt["extractor_args"] = {
                    "youtube": {"fetch_pot": [pot_fetch_mode()], "player_client": [client]}
                }
                attempts.append(alt)
            soft = dict(opts)
            soft["format"] = "b[height<=1080][ext=mp4]/b[height<=1080]/b/bv*+ba"
            soft.pop("postprocessors", None)
            attempts.append(soft)

            last_err = None
            path = None
            with st.spinner("بنزّل الملف... استنى شوية، الصفحة مش هتتحرك."):
                for i, attempt in enumerate(attempts):
                    try:
                        path = _fetch(attempt)
                        last_err = None
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_err = exc
                        _wipe()
                        if i < len(attempts) - 1:
                            time.sleep(2)
                if last_err is not None:
                    raise last_err

            clip_dur = probe_duration(path) if clip else None
            name = safe_name(info["title"]) + (" - جزء" if clip else "") + path.suffix
            size_mb = path.stat().st_size / 1048576
            st.session_state.ready = {
                "file": path.name,
                "name": name,
                "size_mb": round(size_mb, 1),
                "mp3": path.suffix == ".mp3",
                "clip_dur": clip_dur,
            }
        except Exception as exc:  # noqa: BLE001
            st.error(str(exc) if isinstance(exc, ValueError) else err_text(exc))
            with st.expander("تفاصيل تقنية (للإصلاح)"):
                st.code(str(exc)[:600])

ready = st.session_state.ready
if ready:
    big = ready["size_mb"] > STATIC_LIMIT_MB
    if big:
        st.success(f"خلص ({ready['size_mb']} ميجا).")
        st.info(
            "الملف كبير (أكبر من ١٨٠ ميجا)، فمش بينفع ينزل لوحده زي الصغير. "
            "اضغط الزرار اللي تحت وهو هيتحفظ على جهازك."
        )
        st.download_button(
            "احفظ الملف على جهازك",
            data=(DL_DIR / ready["file"]).read_bytes(),
            file_name=ready["name"],
            mime="audio/mpeg" if ready["mp3"] else "video/mp4",
        )
    else:
        st.success(f"خلص ({ready['size_mb']} ميجا) — التنزيل بيبدأ لوحده.")
        components.html(
            f'<a id="dl" href="app/static/dl/{ready["file"]}" download="{ready["name"]}"></a>'
            f'<script>document.getElementById("dl").click();</script>',
            height=0,
        )
        st.download_button(
            "لو التنزيل مبدأش لوحده، اضغط هنا",
            data=(DL_DIR / ready["file"]).read_bytes(),
            file_name=ready["name"],
            mime="audio/mpeg" if ready["mp3"] else "video/mp4",
        )
    if ready.get("clip_dur"):
        st.caption(f"مدة الملف اللي نزل: {ready['clip_dur']} ثانية.")
    st.caption("الملف بيتشال من السيرفر بعد ساعة.")

with st.expander("حالة الخدمة", expanded=True):
    try:
        import yt_dlp_plugins  # noqa: F401
        _plugin = "مركّب"
    except Exception:
        _plugin = "مش مركّب"
    st.write(f"بلوجن PO token: {_plugin}")
    st.write(f"خدمة PO token: {POT_STATE} (fetch_pot={pot_fetch_mode()})")
    if st.button("تجربة توكن GVS يدوي (web)"):
        import base64 as _b64
        import json as _json
        import os as _os
        import urllib.request as _url

        target = (st.session_state.info or {}).get("url") or (url or "").strip()
        vd = _b64.urlsafe_b64encode(_os.urandom(16)).decode().rstrip("=")
        rows = []
        tok = ""
        perr = ""
        try:
            body = _json.dumps({"content_binding": vd, "client": "web"}).encode()
            req = _url.Request(
                "http://127.0.0.1:4416/get_pot",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with _url.urlopen(req, timeout=90) as resp:
                data = _json.loads(resp.read().decode())
            tok = data.get("poToken") or data.get("po_token") or data.get("token") or ""
        except Exception as exc:  # noqa: BLE001
            perr = str(exc)[:120]
        st.write(f"visitor_data={vd[:10]}... | طول التوكن={len(tok)} | خطأ الخدمة={perr}")

        class Cap2:
            def __init__(self):
                self.lines = []

            def debug(self, m):
                self.lines.append(str(m))

            def info(self, m):
                self.lines.append(str(m))

            def warning(self, m):
                self.lines.append(str(m))

            def error(self, m):
                self.lines.append(str(m))

        for client in ("web", "web_embedded"):
            for mode in ("gvs+player", "gvs"):
                if not tok:
                    break
                pts = [f"{client}.gvs+{tok}"] if mode == "gvs" else [f"{client}.gvs+{tok}", f"{client}.player+{tok}"]
                cap = Cap2()
                probe = base_opts()
                probe["verbose"] = True
                probe["logger"] = cap
                probe["format"] = "18/b[ext=mp4]/b"
                probe["outtmpl"] = str(DL_DIR / f"tok_{client}_{mode}_%(id)s.%(ext)s")
                probe["extractor_args"] = {
                    "youtube": {
                        "player_client": [client],
                        "visitor_data": [vd],
                        "po_token": pts,
                    }
                }
                status = "نجح"
                err = ""
                size = ""
                try:
                    with yt_dlp.YoutubeDL(probe) as ydl:
                        info = ydl.extract_info(target, download=True)
                        rd = (info.get("requested_downloads") or [{}])[0]
                        size = str(round((rd.get("filesize") or 0) / 1048576, 1)) + "MB"
                except Exception as exc:  # noqa: BLE001
                    status = "فشل"
                    err = str(exc)[:120]
                rows.append(f"{client} | {mode} | {status} | {size} | {err}")
        st.write("العميل | التوكن | النتيجة | الحجم | الخطأ")
        for r in rows:
            st.write(r)

    if st.button("تشخيص يوتيوب (يسجّل سطور الـPO token)"):
        class Cap:
            def __init__(self):
                self.lines = []

            def debug(self, m):
                self.lines.append(str(m))

            def info(self, m):
                self.lines.append(str(m))

            def warning(self, m):
                self.lines.append(str(m))

            def error(self, m):
                self.lines.append(str(m))

        cap = Cap()
        diag = base_opts()
        diag["verbose"] = True
        diag["logger"] = cap
        diag["skip_download"] = True
        target = (st.session_state.info or {}).get("url") or (url or "").strip()
        try:
            with yt_dlp.YoutubeDL(diag) as ydl:
                ydl.extract_info(target, download=False)
        except Exception as exc:  # noqa: BLE001
            st.write(f"فشل: {str(exc)[:200]}")
        keep = [ln for ln in cap.lines if "pot" in ln.lower() or "token" in ln.lower() or "client" in ln.lower()]
        st.code("\n".join(keep[-40:]) or "مفيش سطور")
    st.write(f"yt-dlp: {yt_dlp.version.__version__}")
