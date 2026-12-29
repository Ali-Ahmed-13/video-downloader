# تحميل فيديوهات — Streamlit

واجهة عربية بسيطة: تحط لينك (يوتيوب/انستجرام/فيسبوك)، تختار الجودة، وتنزّل الفيديو
كامل أو جزء منه (من وقت لوقت). الملف بيتحفظ على جهازك على طول.

- `app.py` — التطبيق.
- `packages.txt` — ffmpeg.
- `requirements.txt` — streamlit + yt-dlp.
- `.streamlit/config.toml` — تشغيل خدمة الملفات الثابتة.

## النشر على Streamlit Community Cloud

1. share.streamlit.io → Sign in with GitHub.
2. New app → اختار الريبو → Main file path: `app.py` → Deploy.
