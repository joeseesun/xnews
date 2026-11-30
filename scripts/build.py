#!/usr/bin/env python3
"""Build X News static site from content/articles/*.json and content/columns/*.json → public."""
from __future__ import annotations

import html
import hashlib
import json
import re
import sys
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content" / "articles"
COLUMNS = ROOT / "content" / "columns"
PUBLIC = ROOT / "public"
sys.path.insert(0, str(ROOT / 'scripts'))
from search_metadata import metadata, discovery_files
from source_markdown import render_source_markdown, render_markdown, paragraph_end, normalize_paragraph

SITE_URL = "https://xnews.qiaomu.ai"
SITE_NAME = "X News"
UMAMI_WEBSITE_ID = "31e0098c-6852-46b6-899c-11eed5ed16e1"
if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", UMAMI_WEBSITE_ID):
    raise ValueError("A valid production Umami website ID is required")
SITE_SUB = "海外创始人长文 · AI 视频 · 乔木中文改写"
TZ_SH = timezone(timedelta(hours=8))

# Presentation sources; public assets are regenerated from these files.
CSS = (ROOT / "src" / "site.css").read_text(encoding="utf-8")
JS = (ROOT / "src" / "site.js").read_text(encoding="utf-8")
CSS_FILE = '/static/app.' + hashlib.sha256(CSS.encode()).hexdigest()[:12] + '.css'
JS_FILE = '/static/app.' + hashlib.sha256(JS.encode()).hexdigest()[:12] + '.js'

READER_PREFS_TOGGLE = (
    '<button type="button" class="icon-button reader-prefs-toggle" data-reader-prefs-toggle '
    'title="阅读设置：背景、字体、字号、行距、版心" aria-label="阅读设置" aria-expanded="false">'
    '<span aria-hidden="true">Aa</span></button>'
)
READER_PREFS_TEXT_TOGGLE = (
    '<button type="button" class="reader-prefs-text" data-reader-prefs-toggle '
    'title="阅读设置：背景、字体、字号、行距、版心" aria-label="阅读设置" aria-expanded="false">'
    'Aa</button>'
)
READER_PREFS_PANEL = """
<div id="reader-preferences" class="reader-preferences" hidden role="dialog" aria-label="阅读设置">
  <div class="reader-pref-head"><strong>阅读设置</strong><button type="button" class="reader-pref-reset" data-reader-reset>恢复默认</button></div>
  <div class="reader-pref-row"><span>背景</span><div class="reader-pref-seg" role="group" aria-label="背景">
    <button type="button" data-pref="paper" data-value="light">浅色</button>
    <button type="button" data-pref="paper" data-value="sepia">护眼</button>
    <button type="button" data-pref="paper" data-value="dark">深色</button>
  </div></div>
  <div class="reader-pref-row"><span>字体</span><div class="reader-pref-seg" role="group" aria-label="字体">
    <button type="button" data-pref="font" data-value="default">系统默认</button>
    <button type="button" data-pref="font" data-value="sans">思源黑体</button>
    <button type="button" data-pref="font" data-value="serif">思源宋体</button>
    <button type="button" data-pref="font" data-value="kai">霞鹜文楷</button>
  </div></div>
  <div class="reader-pref-row"><span>字号</span><div class="reader-pref-size reader-pref-seg" role="group" aria-label="字号">
    <button type="button" data-reader-font-step="-1" aria-label="减小字号">A−</button>
    <output id="reader-font-size-value">17</output>
    <button type="button" data-reader-font-step="1" aria-label="增大字号">A+</button>
  </div></div>
  <div class="reader-pref-row"><span>行距</span><div class="reader-pref-seg" role="group" aria-label="行距">
    <button type="button" data-pref="lineHeight" data-value="1.7">紧凑</button>
    <button type="button" data-pref="lineHeight" data-value="1.9">适中</button>
    <button type="button" data-pref="lineHeight" data-value="2.1">宽松</button>
  </div></div>
  <div class="reader-pref-row"><span>版心宽度</span><div class="reader-pref-seg" role="group" aria-label="版心宽度">
    <button type="button" data-pref="measure" data-value="60">窄栏</button>
    <button type="button" data-pref="measure" data-value="70">标准栏</button>
    <button type="button" data-pref="measure" data-value="80">宽栏</button>
  </div></div>
</div>
"""
# Verified, rendering-only copies of small public images; never rewrite content or RSS URLs.
MEDIA_MANIFEST = json.loads((ROOT / "src" / "media-manifest.json").read_text(encoding="utf-8")) if (ROOT / "src" / "media-manifest.json").exists() else {"assets": []}
LOCAL_MEDIA = {asset["source_url"]: asset["local_url"] for asset in MEDIA_MANIFEST.get("assets", [])}


def local_media_url(url: str) -> str:
    local = LOCAL_MEDIA.get(url, "")
    if local.startswith("/media/") and (PUBLIC / local.lstrip("/")).is_file():
        return local
    return url



def md_to_html(md: str) -> str:
    return render_markdown(md)


def parse_ingested_dt(a: dict) -> datetime | None:
    """Site-first publication time. Missing/invalid values are sortable sentinels, not guessed dates."""
    raw = a.get("ingested_at")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def ingested_sort_key(a: dict) -> tuple:
    """Newest site ingest first; invalid/missing last; stable id tie-breaker."""
    dt = parse_ingested_dt(a)
    if dt is None:
        # Predictable: undated items sink below dated ones, still stable by id.
        return (1, datetime.min.replace(tzinfo=timezone.utc), a["id"])
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_SH)
    return (0, -dt.timestamp(), a["id"])


def load_articles() -> list[dict]:
    items = []
    for path in sorted(CONTENT.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_file"] = path.name
        items.append(data)
    # Homepage/archive/RSS item order follow first site ingest, never rebuild time.
    items.sort(key=ingested_sort_key)
    return items


def render_original_text(a: dict) -> str:
    orig = a.get("original") or {}
    text = (orig.get("text_md") or "").strip()
    if orig.get("markdown_base_url"):
        return render_source_markdown(text, orig["markdown_base_url"])
    return md_to_html(text)


def fmt_date(date: str) -> str:
    try:
        d = datetime.strptime(date, "%Y-%m-%d")
        week = "一二三四五六日"[d.weekday()]
        return f"{d.year}年{d.month}月{d.day}日 · 周{week}"
    except ValueError:
        return date


def source_date(a: dict) -> str:
    """Calendar day of the original source; never invent from ingest or build time."""
    return a["date"]


def ingested_date(a: dict) -> str:
    """Asia/Shanghai calendar day of first site publication when recorded."""
    dt = parse_ingested_dt(a)
    if dt is None:
        return source_date(a)
    return dt.astimezone(TZ_SH).date().isoformat()


def fmt_short_date(date: str) -> str:
    if len(date) >= 10 and date[4] == "-" and date[7] == "-":
        return date[5:].replace("-", ".")
    return date


def parse_dt(a: dict) -> datetime:
    """RSS pubDate stays on the recorded original source timestamp."""
    raw = a.get("published_at") or f"{a['date']}T12:00:00+08:00"
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return datetime.strptime(a["date"], "%Y-%m-%d").replace(tzinfo=TZ_SH)


def shell(title: str, body_main: str, *, description: str = "", active: str = "home", canonical: str = "/", article: dict | None = None) -> str:
    desc = html.escape(description or SITE_SUB)
    canon = SITE_URL.rstrip("/") + canonical
    image = cover_asset(article)[0] if article else ""
    search_meta = metadata(title, description or SITE_SUB, canonical, article, image) if canonical != "/404" else '<meta name="robots" content="noindex">'
    canonical_tag = f'<link rel="canonical" href="{html.escape(canon)}">' if canonical != "/404" else ""
    is_list = active in ("home", "archive") and canonical in ("/", "/archive")
    dialog = f'''<dialog class="reader-sheet" id="reader-sheet" aria-labelledby="sheet-label">
  <header class="sheet-bar"><button type="button" class="sheet-close" data-close-sheet><span aria-hidden="true">×</span>返回选刊</button><span class="sheet-brand" id="sheet-label">X News · 阅读</span><div class="reader-chrome">{READER_PREFS_TEXT_TOGGLE}<a href="/" data-sheet-permalink target="_blank" rel="noopener noreferrer">独立页面 ↗</a></div></header>
  <div class="sheet-scroll" tabindex="-1"></div>
</dialog>''' if is_list else ""
    def current(route):
        return ' aria-current="page"' if active == route else ""
    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta name="referrer" content="no-referrer">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{desc}">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#fffefa">
<meta property="og:type" content="{'article' if canonical.startswith('/a/') or (article and article.get('type') == 'curated_column') else 'website'}">
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{html.escape(canon)}">
{canonical_tag}
{search_meta}
<link rel="alternate" type="application/rss+xml" title="{SITE_NAME}" href="/feed.xml">
<link rel="alternate" type="application/rss+xml" title="{SITE_NAME} · 中文圈专栏" href="/feed-zh.xml">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='-7 -7 58 58'%3E%3Crect x='-7' y='-7' width='58' height='58' rx='5' fill='%231b1d18'/%3E%3Cpath fill='%23fffefa' d='M2 0h11l29 44H31zM32 0h10L26 18l-5-7zM17 26l5 7-10 11H2z'/%3E%3C/svg%3E">
<script>try{{var d=document.documentElement,s=d.style,t=localStorage.getItem('xn.theme');if(t==='light'||t==='dark')d.dataset.theme=t;var r=JSON.parse(localStorage.getItem('xn.reader')||'{{}}');if(r.paper==='dark')d.dataset.theme='dark';else if(r.paper==='sepia'&&t!=='dark')d.dataset.paper='sepia';var m={{60:'36em',70:'39em',80:'42em'}};if(r.fontSize>=14&&r.fontSize<=24)s.setProperty('--reader-font-size',r.fontSize+'px');if(r.lineHeight)s.setProperty('--reader-line-height',String(r.lineHeight));if(m[r.measure])s.setProperty('--reader-measure',m[r.measure]);if(r.font==='sans'||r.font==='serif'||r.font==='kai')d.dataset.readerFont=r.font}}catch(e){{}}</script>
<style data-source="{CSS_FILE}">{CSS}</style>
<script defer src="https://umami.qiaomu.ai/script.js" data-website-id="{UMAMI_WEBSITE_ID}" data-domains="xnews.qiaomu.ai" data-exclude-search="true" data-exclude-hash="true"></script>
</head>
<body>
<a class="skip" href="#main">跳到正文</a>
<header class="site-header">
  <a class="brand" href="/" aria-label="X News 海外发现首页"><span class="brand-wordmark" aria-hidden="true"><svg class="brand-mark" viewBox="0 0 44 44" fill="currentColor"><path d="M2 0h11l29 44H31zM32 0h10L26 18l-5-7zM17 26l5 7-10 11H2z"/></svg><span class="brand-name">News<span class="brand-period">.</span></span></span><span class="brand-sub">海外发现<span>英文原作 · 中文视角</span></span></a>
  <div class="header-side"><nav class="site-nav" aria-label="主导航"><a href="/"{current('home')}>精选</a><a class="archive-nav" href="/archive"{current('archive')}>往期</a><a href="/zh"{current('zh')}>中文圈</a><a href="/feed.xml" aria-label="订阅全文 RSS">订阅 RSS <span aria-hidden="true">↗</span></a></nav><div class="reader-chrome"><button type="button" class="icon-button" id="theme-btn" aria-label="切换为暗色主题" aria-pressed="false"><svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16Z" fill="currentColor" stroke="none"/></svg></button>{READER_PREFS_TOGGLE}</div></div>
</header>
<main class="site-main" id="main">
{body_main}
</main>
<footer class="site-footer"><span>海外创始人长文 · 乔木中文改写<br>中文圈专栏单独更新 · 中国标准时间（UTC+8）</span><nav class="footer-links" aria-label="页尾导航"><a href="/feed.xml">全文 RSS ↗</a><a href="/feed-zh.xml">中文圈 RSS ↗</a><a href="/archive">全部文章</a><a href="/about">关于</a></nav></footer>
{dialog}
{READER_PREFS_PANEL}
<script data-source="{JS_FILE}">{JS}</script>
</body>
</html>
'''


def source_label(src: dict) -> str:
    t = src.get("type", "link")
    if t == "x_post":
        return f"X · @{src.get('handle','')}"
    if t == "x_article":
        return f"X Article · @{src.get('handle','')}"
    if t == "youtube":
        return "YouTube"
    return src.get("author") or "原文"




def youtube_id(url: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|embed/)([A-Za-z0-9_-]{6,})", url or "")
    return m.group(1) if m else ""


def original_notice(a: dict) -> str:
    """Describe availability, never turn stored video excerpts into claimed transcripts."""
    original = a.get("original") or {}
    if original.get("completeness") in ("excerpt", "partial") or a["id"] == "deepseek-super-agent-harness":
        return "视频原文摘录，非完整逐字稿；请以原视频为准。" if a["source"].get("type") == "youtube" else "当前保留的是原文摘录，完整内容请查看原文链接。"
    if not original.get("text_md"):
        return "此条目暂未保存原文文字；媒体与原文链接仍可查看。"
    return ""


def media_id(media: dict) -> str:
    """Persist explicit IDs for new media; existing source objects need not be rewritten."""
    explicit = media.get("id")
    if explicit:
        if not isinstance(explicit, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", explicit):
            raise ValueError("Invalid original media ID")
        return explicit
    identity = media.get("type", "") + "\n" + media.get("url", "")
    return "m_" + hashlib.sha256(identity.encode()).hexdigest()[:16]


def rewrite_media_plan(a: dict) -> tuple[dict, list]:
    """Fail closed on silent media loss, fabricated references or ambiguous placement."""
    available = {}
    for media in (a.get("original") or {}).get("media") or []:
        mid = media_id(media)
        if mid in available and available[mid] != media:
            raise ValueError(f"{a['id']}: media ID collision {mid}")
        available[mid] = media
    references = a.get("rewrite_media", [])
    if not isinstance(references, list):
        raise ValueError(f"{a['id']}: rewrite_media must be an ordered array")
    seen = set()
    for ref in references:
        mid = ref.get("media_id")
        if mid not in available or mid in seen:
            raise ValueError(f"{a['id']}: unknown or repeated rewrite media {mid}")
        seen.add(mid)
        if "omit_reason" in ref:
            if not isinstance(ref["omit_reason"], str) or not ref["omit_reason"].strip():
                raise ValueError(f"{a['id']}: omission needs an explicit reason")
            continue
        if not available[mid].get("url"):
            raise ValueError(f"{a['id']}: missing URL needs an explicit omission reason")
        if ref.get("evidence") not in ("source_metadata_only", "source_position_verified"):
            raise ValueError(f"{a['id']}: reference must state its placement evidence")
        if ref.get("placement") not in ("after_body", "after_paragraph"):
            raise ValueError(f"{a['id']}: invalid rewrite media placement")
        if ref.get("placement") == "after_body" and not (ref.get("placement_note") or "").strip():
            raise ValueError(f"{a['id']}: uncertain placement must be labeled")
        if ref.get("placement") == "after_paragraph":
            if ref.get("evidence") != "source_position_verified":
                raise ValueError(f"{a['id']}: precise placement requires source-position evidence")
            anchor = ref.get("after_md", "")
            try:
                paragraph_end(a["body_md"], anchor)
            except ValueError as error:
                raise ValueError(f"{a['id']}: {error}") from error
    if set(available) != seen:
        raise ValueError(f"{a['id']}: original media missing from rewrite_media: {sorted(set(available) - seen)}")
    return available, references


def render_rewrite(a: dict, *, rss: bool = False) -> str:
    available, refs = rewrite_media_plan(a)
    insertions = {}
    groups = {}
    omissions = []
    for ref in refs:
        if "omit_reason" in ref:
            omissions.append(f'<p class="completeness-note">原文媒体未在改写中展示：{html.escape(ref["omit_reason"])}</p>')
            continue
        key = (ref["placement"], normalize_paragraph(ref.get("after_md", "")))
        groups.setdefault(key, []).append((available[ref["media_id"]], ref.get("placement_note", "")))
    appended = []
    for (placement, anchor), entries in groups.items():
        media = [entry[0] for entry in entries]
        note = " ".join(dict.fromkeys(entry[1] for entry in entries if entry[1]))
        rendered = rss_media_html(media) if rss else render_media_html(media, a["source"]["url"])
        label = "原文附带媒体" if placement == "after_body" else "原文媒体"
        notice = f'<p class="completeness-note">{html.escape(note)}</p>' if note else ""
        heading = f'<h3 class="source-media-heading">{label}</h3>' if placement == "after_body" else ""
        block = f'<section class="rewrite-source-media" aria-label="{label}">{heading}{notice}{rendered}</section>'
        if placement == "after_paragraph":
            insertions[anchor] = block
        else:
            appended.append(block)
    body = render_markdown(a["body_md"], after_paragraph=insertions)
    return body + "\n" + "\n".join(appended + omissions)


def render_media_html(media: list, source_url: str = "") -> str:
    if not media:
        return ""
    parts = ['<div class="original-media">']
    seen = set()
    for m in media:
        mid = media_id(m)
        if mid in seen:
            continue
        seen.add(mid)
        t = (m or {}).get("type") or ""
        url = (m or {}).get("url") or ""
        if not url:
            continue
        u = html.escape(url, quote=True)
        alt = html.escape((m or {}).get("alt") or "原帖配图", quote=True)
        poster = (m or {}).get("poster") or ""
        fallback = html.escape(source_url or url, quote=True)
        if t == "image":
            rendered = f'<img src="{html.escape(local_media_url(url), quote=True)}" data-original-src="{u}" alt="{alt}" loading="lazy" decoding="async" referrerpolicy="no-referrer">'
            label = "原帖图片"
        elif t in ("video", "x_video"):
            poster_attr = f' poster="{html.escape(local_media_url(poster), quote=True)}" data-original-poster="{html.escape(poster, quote=True)}"' if poster else ""
            rendered = f'<video controls playsinline preload="none" src="{u}"{poster_attr} aria-label="原帖视频"></video>'
            if poster:
                rendered += f'<img class="video-poster-fallback" data-video-fallback src="{html.escape(local_media_url(poster), quote=True)}" alt="原视频封面" loading="lazy" hidden>'
            label = "原帖视频 · 外部播放"
        elif t == "audio":
            rendered = f'<audio controls preload="none" src="{u}" aria-label="原帖音频"></audio>'
            label = "原帖音频"
        elif t == "youtube" and youtube_id(url):
            vid = html.escape(youtube_id(url), quote=True)
            rendered = (f'<div class="yt"><iframe src="https://www.youtube-nocookie.com/embed/{vid}" '
                        'title="原视频（需手动播放）" allow="encrypted-media; picture-in-picture; fullscreen" '
                        'referrerpolicy="strict-origin-when-cross-origin" allowfullscreen loading="lazy"></iframe></div>')
            label = "外部播放器 · 需手动播放"
        else:
            parts.append(f'<p><a href="{u}" target="_blank" rel="noopener noreferrer">打开原始媒体 ↗</a></p>')
            continue
        parts.append(f'''<figure class="media-figure" data-media-id="{html.escape(mid, quote=True)}"><div class="media-frame">{rendered}<p class="media-error" role="status" hidden>媒体未能载入，请通过下方原文链接查看。</p></div><figcaption><span>{label}</span><a href="{fallback}" target="_blank" rel="noopener noreferrer">无法显示？去原文查看 ↗</a></figcaption></figure>''')
    parts.append("</div>")
    return "\n".join(parts) if len(parts) > 2 else ""


def render_original_section(a: dict) -> str:
    orig = a.get("original") or {}
    text = (orig.get("text_md") or "").strip()
    title = (orig.get("title") or "").strip()
    title_html = f'<h3 class="original-title">{html.escape(title)}</h3>' if title else ""
    notice = original_notice(a)
    notice_html = f'<p class="completeness-note">{html.escape(notice)}</p>' if notice else ""
    body = render_original_text(a) if text else ""
    lang = html.escape(orig.get("lang") or "en", quote=True)
    return f'''<section class="reader-panel" id="original" data-reader-panel="original" aria-label="原文">
<h2 class="section-heading">原文</h2>{notice_html}{title_html}
{render_media_html(orig.get('media') or [], a['source']['url'])}
<div class="prose" lang="{lang}">{body}</div>
</section>'''


def rss_media_html(media: list) -> str:
    """Upstream media URLs, once per section; no local-path leakage into RSS."""
    parts, seen = [], set()
    for m in media:
        mid = media_id(m)
        if mid in seen:
            continue
        seen.add(mid)
        url = m.get("url") or ""
        if not url:
            continue
        u = html.escape(url, quote=True)
        alt = html.escape(m.get("alt") or "", quote=True)
        t = m.get("type", "")
        poster = m.get("poster") or ""
        poster_attr = f' poster="{html.escape(poster, quote=True)}"' if poster else ""
        if t == "image":
            rendered = f'<img src="{u}" alt="{alt}">'
        elif t in ("video", "x_video"):
            rendered = f'<video controls playsinline preload="none" src="{u}"{poster_attr}></video>'
        elif t == "audio":
            rendered = f'<audio controls preload="none" src="{u}"></audio>'
        elif t == "youtube" and youtube_id(url):
            vid = html.escape(youtube_id(url))
            rendered = f'<iframe width="560" height="315" src="https://www.youtube-nocookie.com/embed/{vid}" title="原视频（手动播放）" loading="lazy" allowfullscreen></iframe>'
        else:
            rendered = ""
        parts.append(f'<figure data-media-id="{html.escape(mid)}">{rendered}<figcaption><a href="{u}">打开原始媒体 ↗</a></figcaption></figure>')
    return "\n".join(parts)



def cover_asset(a: dict) -> tuple[str, str]:
    for media in (a.get("original") or {}).get("media") or []:
        if media.get("type") == "image" and media.get("url"):
            return local_media_url(media["url"]), media.get("alt") or "原帖配图"
        if media.get("poster"):
            return local_media_url(media["poster"]), "原视频封面"
        if media.get("type") == "youtube" and youtube_id(media.get("url") or ""):
            return f'https://i.ytimg.com/vi/{youtube_id(media["url"])}/hqdefault.jpg', "原视频封面"
    return "", ""


def story_type(a: dict) -> str:
    source_type = a["source"].get("type")
    if source_type == "youtube":
        return "视频"
    if source_type == "x_article":
        return "X Article"
    if any(m.get("type") in ("video", "x_video", "youtube") for m in (a.get("original") or {}).get("media") or []):
        return "长帖 / 视频"
    return "长帖" if source_type == "x_post" else "文章"


def cover_word(a: dict) -> str:
    # Use stored names or numbers from the actual title, not invented editorial claims.
    if "$300" in a["title"]:
        return "$300"
    name = a["source"].get("author") or a["source"].get("handle") or SITE_NAME
    if "/" in name:
        name = a["source"].get("handle") or name.split("/")[0]
    return name.split()[0] if name.split() else SITE_NAME


def reading_minutes(a: dict) -> int:
    """Approximate Chinese reading time; video duration is deliberately excluded."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", a.get("body_md") or "")
    units = len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9]+", text))
    return max(1, (units + 299) // 300)


def discovery_tools(articles: list[dict], *, archive: bool = False) -> str:
    videos = sum("视频" in story_type(a) for a in articles)
    return f'''<section class="discovery" data-discovery data-default-view="{'list' if archive else 'journal'}" aria-label="查找文章" hidden>
<div class="discovery-top"><div class="filter-group" role="group" aria-label="内容类型">
<button type="button" data-filter="all" aria-pressed="true">全部 <span>{len(articles)}</span></button>
<button type="button" data-filter="text" aria-pressed="false">图文 <span>{len(articles) - videos}</span></button>
<button type="button" data-filter="video" aria-pressed="false">含视频 <span>{videos}</span></button></div>
<div class="search-field"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg><label class="sr-only" for="story-search">搜索标题、作者或主题</label><input id="story-search" type="search" name="q" placeholder="搜索标题、作者或主题" autocomplete="off" aria-controls="news-grid"><button type="button" data-clear-search aria-label="清除搜索" hidden>×</button></div></div>
<div class="discovery-bottom"><p data-result-count role="status" aria-live="polite" aria-atomic="true"></p><div class="view-switch" role="group" aria-label="浏览方式"><button type="button" data-layout="journal" aria-pressed="true"><svg viewBox="0 0 18 18" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M2 2h5v14H2zM11 2h5v5h-5zM11 11h5v5h-5z"/></svg>影像刊</button><button type="button" data-layout="list" aria-pressed="false"><svg viewBox="0 0 18 18" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M2 3h14M2 9h14M2 15h14"/></svg>速览</button></div></div>
</section>'''


def discovery_empty() -> str:
    return '''<section class="search-empty" data-search-empty hidden><p class="empty-symbol" aria-hidden="true">↳</p><h2>没有找到匹配的文章</h2><p data-empty-description></p><button class="reset-button" type="button" data-reset-filters>查看全部文章</button></section>'''


def build_feed_items(articles: list[dict]) -> str:
    if not articles:
        return '<section class="empty-state"><h2>还没有文章</h2><p>稍后再来，或先订阅 <a href="/feed.xml">全文 RSS</a>。</p></section>'
    rows = []
    for index, a in enumerate(articles):
        src = a["source"]
        image, alt = cover_asset(a)
        slug = html.escape(a["id"], quote=True)
        kind = story_type(a)
        author = html.escape(src.get("author") or src.get("handle") or "原作者")
        classes = ["news-card", "card--media" if image else "card--text"]
        if index == 0 and image:
            classes.append("is-featured")
        if not image:
            classes.append("tone-ink" if index % 3 == 1 else "tone-sage" if index % 3 == 2 else "tone-paper")
        word = html.escape(cover_word(a))
        if image:
            badge = f'<span class="cover-badge">▶ {html.escape(kind)}</span>' if "视频" in kind else ""
            cover = f'''<div class="cover" data-cover><div class="cover-fallback" aria-hidden="true"><span class="cover-word">{word}</span></div><img src="{html.escape(image, quote=True)}" alt="{html.escape(alt, quote=True)}" loading="{'eager' if index == 0 else 'lazy'}" decoding="async" {'fetchpriority="high"' if index == 0 else ''} referrerpolicy="no-referrer">{badge}</div>'''
        else:
            cover = f'<div class="type-cover" aria-hidden="true"><span class="type-index">{index + 1:02d} / VOICES</span><span class="cover-word">{word}<span class="type-dot">.</span></span></div>'
        search = html.escape(' '.join([a['title'], a.get('dek') or '', src.get('author') or '', src.get('handle') or '', ' '.join(a.get('tags') or [])]), quote=True)
        site_day = ingested_date(a)
        orig_day = source_date(a)
        if site_day != orig_day:
            date_meta = f'<time datetime="{html.escape(site_day, quote=True)}">收录 {html.escape(fmt_short_date(site_day))}</time><span>原文 {html.escape(fmt_short_date(orig_day))}</span>'
        else:
            date_meta = f'<time datetime="{html.escape(site_day, quote=True)}">{html.escape(fmt_short_date(site_day))}</time>'
        card_body = f'''<div class="card-body"><div class="card-meta"><span>{html.escape(kind)} / {author}</span>{date_meta}</div>
<h2 class="card-title">{html.escape(a['title'])}</h2><p class="card-dek">{html.escape(a.get('dek') or '')}</p><div class="card-end"><span>中文约 {reading_minutes(a)} 分钟</span><span class="card-read">阅读全文 <span class="card-arrow" aria-hidden="true">→</span></span></div></div>'''
        # Lead with the headline, keeping source and visual reading order identical.
        card_content = card_body + cover if "is-featured" in classes else cover + card_body
        rows.append(f'''<article class="{' '.join(classes)}" id="story-{slug}" data-kind="{'video' if '视频' in kind else 'text'}" data-search="{search}">
<a class="card-link" href="/a/{slug}" id="read-{slug}" data-open-reader data-reader-src="{reader_url(a)}" data-source-url="{html.escape(src['url'], quote=True)}">
{card_content}
</a><a class="cover-error-link" href="{html.escape(src['url'], quote=True)}" target="_blank" rel="noopener noreferrer">封面未能显示 · 去原文查看 ↗</a>
</article>''')
    return '\n'.join(rows)


def render_article(a: dict) -> str:
    src = a["source"]
    source_url = html.escape(src["url"], quote=True)
    source = source_label(src)
    kind = story_type(a)
    kicker = source if kind in source else f"{source} / {kind}"
    related = f'<a href="{html.escape(src["related_url"], quote=True)}" target="_blank" rel="noopener noreferrer">相关链接 ↗</a>' if src.get("related_url") else ""
    return f'''<article class="article-reader" data-article-id="{html.escape(a['id'], quote=True)}">
<a class="article-back" href="/">← 返回选刊</a>
<header class="article-header"><p class="article-kicker">{html.escape(kicker)}</p><h1>{html.escape(a['title'])}</h1><p class="article-dek">{html.escape(a.get('dek') or '')}</p><div class="article-meta"><time datetime="{html.escape(ingested_date(a), quote=True)}">本站收录 {fmt_date(ingested_date(a))}</time><span>原文发布 {fmt_date(source_date(a))}</span><span>原作者：{html.escape(src.get('author') or '')}</span><span>中文改写：<a href="/about">X News · 乔木</a></span><span>{' · '.join(html.escape(t) for t in a.get('tags') or [])}</span></div></header>
<nav class="reader-tabs" aria-label="文章版本与来源"><div data-tabs><a href="#rewrite" id="tab-rewrite" data-view="rewrite">乔木改写</a><a href="#original" id="tab-original" data-view="original">原文</a></div><a class="reader-source" href="{source_url}" target="_blank" rel="noopener noreferrer">原文链接 ↗</a>{READER_PREFS_TEXT_TOGGLE}<div class="reading-position" hidden><progress max="100" value="0" aria-label="当前版本阅读进度"></progress><span data-reading-percent aria-hidden="true">0%</span></div></nav>
<section class="reader-panel" id="rewrite" data-reader-panel="rewrite" aria-label="乔木改写"><h2 class="section-heading">乔木改写</h2><div class="prose">{render_rewrite(a)}</div></section>
{render_original_section(a)}
<footer class="source-box"><span>内容来自原作者；中文为乔木风格改写，非逐字翻译。</span><div><a href="{source_url}" target="_blank" rel="noopener noreferrer">打开原文 ↗</a>{related}</div></footer>
</article>'''


def reader_document(a: dict) -> str:
    """The in-page reader needs the article, not another copy of the site shell."""
    return f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(a["title"])} · {SITE_NAME}</title><meta name="robots" content="noindex"></head><body>{render_article(a)}</body></html>'


def reader_url(a: dict) -> str:
    digest = hashlib.sha256(reader_document(a).encode()).hexdigest()[:12]
    return f'/read/{a["id"]}.{digest}.html'


def rss_full_html(a: dict) -> str:
    """Full article HTML for RSS readers (description + content:encoded)."""
    src = a["source"]
    body = render_rewrite(a, rss=True)
    parts = []
    dek = (a.get("dek") or "").strip()
    if dek:
        parts.append(f"<p><em>{html.escape(dek)}</em></p>")
    parts.append("<h2>乔木改写</h2>")
    parts.append(body)
    orig = a.get("original") or {}
    otext = (orig.get("text_md") or "").strip()
    omedia = orig.get("media") or []
    if otext or omedia:
        parts.append("<h2>原文</h2>")
        notice = original_notice(a)
        if notice:
            parts.append(f"<p>{html.escape(notice)}</p>")
        otitle = (orig.get("title") or "").strip()
        if otitle:
            parts.append(f"<p><em>{html.escape(otitle)}</em></p>")
        media_html = rss_media_html(omedia)
        if media_html:
            parts.append(media_html)
        if otext:
            parts.append(render_original_text(a))
    parts.append(
        "<p><strong>原文链接：</strong>"
        f'<a href="{html.escape(src["url"])}">{html.escape(src["url"])}</a></p>'
    )
    if src.get("related_url"):
        parts.append(
            "<p><strong>相关链接：</strong>"
            f'<a href="{html.escape(src["related_url"])}">{html.escape(src["related_url"])}</a></p>'
        )
    return "\n".join(parts)


def markdown_label(value: str) -> str:
    """Plain metadata must not create Markdown/HTML in the exported rewrite."""
    value = html.escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\`*_{}\[\]()#!|])", r"\\\1", value)


def markdown_media(media: dict) -> str:
    # Angle-delimited destinations support parentheses; encode whitespace and
    # delimiters so a metadata URL cannot terminate the Markdown destination.
    url = quote(media["url"], safe="/:#?&=%@+;,~!$'()*[]")
    kind = media.get("type")
    if kind == "image":
        return f'![{markdown_label(media.get("alt") or "原帖图片")}](<{url}>)'
    label = "收听原始音频" if kind == "audio" else "观看原视频" if kind in ("video", "x_video", "youtube") else "打开原始媒体"
    return f"[{label}](<{url}>)"


def render_rewrite_markdown(a: dict) -> str:
    """Published body with its validated media placements; never original prose."""
    available, refs = rewrite_media_plan(a)
    groups, omissions = {}, []
    for ref in refs:
        if "omit_reason" in ref:
            omissions.append("原文媒体未在改写中展示：" + markdown_label(ref["omit_reason"]))
            continue
        key = (ref["placement"], normalize_paragraph(ref.get("after_md", "")))
        groups.setdefault(key, []).append((available[ref["media_id"]], ref.get("placement_note", "")))
    body = a["body_md"]
    # Keep the source Markdown and whitespace intact, inserting only at the
    # exact complete paragraph already checked by rewrite_media_plan.
    insertions = []
    appended = []
    for (placement, anchor), entries in groups.items():
        label = "原文附带媒体" if placement == "after_body" else "原文媒体"
        note = " ".join(dict.fromkeys(entry[1] for entry in entries if entry[1]))
        parts = ["### " + label] if placement == "after_body" else []
        if note:
            parts.append(markdown_label(note))
        parts.extend(markdown_media(media) for media, _ in entries)
        block = "\n\n".join(parts)
        if placement == "after_paragraph":
            insertions.append((paragraph_end(body, anchor), "\n\n" + block))
        else:
            appended.append(block)
    for offset, fragment in sorted(insertions, reverse=True):
        body = body[:offset] + fragment + body[offset:]
    return body + ("\n\n" + "\n\n".join(appended + omissions) if appended or omissions else "")


def rss_versions(a: dict) -> dict:
    """Version 1 transport: two self-contained bodies for aware RSS readers."""
    orig, src = a.get("original") or {}, a["source"]
    title = (orig.get("title") or "").strip() or (src.get("title_en") or "").strip() or "Original source"
    text = (orig.get("text_md") or "").strip()
    parts = [f"<h2>{html.escape(title)}</h2>"]
    notice = original_notice(a) if text else "此条目暂未保存原文文字；媒体与原文链接仍可查看。"
    if notice:
        parts.append(f"<p>{html.escape(notice)}</p>")
    media = orig.get("media") or []
    parts.append(rss_media_html(media))
    if any(not m.get("url") for m in media):
        parts.append("<p>部分原文媒体地址缺失，请通过原文链接查看。</p>")
    if text:
        parts.append(render_original_text(a))
    for label, url in (("原文链接", src["url"]), ("相关链接", src.get("related_url"))):
        if url:
            escaped = html.escape(url, quote=True)
            parts.append(f'<p>{label}：<a href="{escaped}">{escaped}</a></p>')
    return {
        "version": 1,
        "original": {"title": title, "url": src["url"], "lang": (orig.get("lang") or "").strip() or "und", "html": "\n".join(parts)},
        "rewrite": {"title": a["title"], "markdown": render_rewrite_markdown(a), "html": render_rewrite(a, rss=True)},
    }


def build_rss(articles: list[dict]) -> str:
    items = []
    for a in articles:
        link = f"{SITE_URL}/a/{a['id']}"
        dt = parse_dt(a)
        full = rss_full_html(a)
        # CDATA so readers get full HTML; escape any ]]> in body
        cdata = full.replace("]]>", "]]]]><![CDATA[>")
        versions = json.dumps(rss_versions(a), ensure_ascii=False).replace("]]>", "]]]]><![CDATA[>")
        items.append(f"""    <item>
      <title>{xml_escape(a['title'])}</title>
      <link>{xml_escape(link)}</link>
      <guid isPermaLink="true">{xml_escape(link)}</guid>
      <pubDate>{format_datetime(dt.astimezone(timezone.utc))}</pubDate>
      <author>{xml_escape(a['source'].get('author',''))}</author>
      <description><![CDATA[{cdata}]]></description>
      <content:encoded><![CDATA[{cdata}]]></content:encoded>
      <qiaomu:versions><![CDATA[{versions}]]></qiaomu:versions>
    </item>""")
    now = datetime.now(timezone.utc)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:qiaomu="https://qiaomu.ai/ns/rss/1.0">
  <channel>
    <title>{xml_escape(SITE_NAME)}</title>
    <link>{SITE_URL}/</link>
    <description>{xml_escape(SITE_SUB)}</description>
    <language>zh-CN</language>
    <lastBuildDate>{format_datetime(now)}</lastBuildDate>
    <atom:link href="{SITE_URL}/feed.xml" rel="self" type="application/rss+xml"/>
{chr(10).join(items)}
  </channel>
</rss>
"""



def load_columns() -> list[dict]:
    """Daily 中文圈 issues; sorted like articles, never mixed into load_articles()."""
    items = []
    if not COLUMNS.is_dir():
        return items
    for path in sorted(COLUMNS.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("type") != "curated_column":
            raise SystemExit(f"{path.name} must have type curated_column")
        if "source" in data or "original" in data:
            raise SystemExit(f"{path.name} must not use the single-source original/rewrite fields")
        data["_file"] = path.name
        items.append(data)
    items.sort(key=ingested_sort_key)
    return items


def column_url(c: dict) -> str:
    return f"/zh/{c['id']}"


def fmt_source_time(raw: str) -> str:
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_SH)
        local = dt.astimezone(TZ_SH)
        return f"{local.month}月{local.day}日 {local.hour:02d}:{local.minute:02d}"
    except ValueError:
        return raw


def render_column_sources(c: dict) -> str:
    rows = []
    for src in c.get("sources") or []:
        author = html.escape(src.get("author") or "")
        handle = html.escape(src.get("handle") or "")
        url = html.escape(src.get("url") or "", quote=True)
        label = f"{author} @{handle}".strip()
        time_html = ""
        if src.get("published_at"):
            time_html = f' · <time datetime="{html.escape(src["published_at"], quote=True)}">{html.escape(fmt_source_time(src["published_at"]))}</time>'
        rows.append(f'<li><a href="{url}" target="_blank" rel="noopener noreferrer">{label}</a>{time_html}</li>')
    listing = "\n".join(rows)
    return (
        '<section class="column-sources" aria-label="本期相关原帖">\n'
        '<h2 class="section-heading">本期相关原帖</h2>\n'
        '<ul>\n'
        f'{listing}\n'
        '</ul>\n'
        '<p>这是中文圈日刊，不是对单一英文原文的改写。点开作者账号或原帖，可以读到他们自己的话。</p>\n'
        '</section>'
    )


def render_column(c: dict) -> str:
    tags = " · ".join(html.escape(t) for t in c.get("tags") or [])
    return (
        f'<article class="article-reader column-reader" data-column-id="{html.escape(c["id"], quote=True)}">\n'
        '<a class="article-back" href="/">← 返回选刊</a>\n'
        '<header class="article-header">'
        '<p class="article-kicker">中文圈专栏</p>'
        f'<h1>{html.escape(c["title"])}</h1>'
        f'<p class="article-dek">{html.escape(c.get("dek") or "")}</p>'
        '<div class="article-meta">'
        f'<time datetime="{html.escape(c["date"], quote=True)}">刊期 {fmt_date(c["date"])}</time>'
        f'<span>本站收录 {fmt_date(ingested_date(c))}</span>'
        '<span>整理：<a href="/about">X News · 乔木</a></span>'
        f'<span>{tags}</span>'
        '</div></header>\n'
        f'<div class="reader-tools">{READER_PREFS_TEXT_TOGGLE}</div>\n'
        f'<section class="prose" aria-label="专栏正文">{md_to_html(c.get("body_md") or "")}</section>\n'
        f'{render_column_sources(c)}\n'
        '</article>'
    )


def render_column_band(columns: list[dict]) -> str:
    if not columns:
        return ""
    latest = columns[0]
    href = html.escape(column_url(latest), quote=True)
    return (
        '<section class="column-band" aria-label="中文圈专栏">\n'
        '<p class="column-kicker">中文圈专栏 <span aria-hidden="true">/</span> 每日一刊</p>\n'
        f'<a class="column-issue" href="{href}">\n'
        f'<span class="column-badge">中文圈</span><time datetime="{html.escape(latest["date"], quote=True)}">{html.escape(latest["date"].replace("-", "."))}</time>\n'
        f'<h2>{html.escape(latest["title"])}</h2>\n'
        f'<p>{html.escape(latest.get("dek") or "")}</p>\n'
        '<span class="column-read">阅读本期 <span aria-hidden="true">→</span></span>\n'
        '</a>\n'
        '<p class="column-subscribe"><a href="/feed-zh.xml">订阅中文圈 RSS ↗</a> · <a href="/zh">往期专栏</a></p>\n'
        '</section>'
    )


def render_column_index(columns: list[dict]) -> str:
    if not columns:
        rows = "<p>还没有中文圈专栏。</p>"
    else:
        items = []
        for c in columns:
            items.append(
                f'<a href="{html.escape(column_url(c), quote=True)}">'
                f'<span class="column-badge">中文圈</span>'
                f'<time datetime="{html.escape(c["date"], quote=True)}">{html.escape(fmt_date(c["date"]))}</time>'
                f'<h2>{html.escape(c["title"])}</h2>'
                f'<p>{html.escape(c.get("dek") or "")}</p>'
                '</a>'
            )
        rows = "\n".join(items)
    return (
        '<section class="edition-line"><div>'
        '<p class="edition-kicker">中文圈专栏</p>'
        '<h1 tabindex="-1">中文推特圈日刊</h1>'
        '<p>按主题整理的一日专栏，不是对单一英文原文的改写。海外发现仍在精选和全文 RSS 里。</p>'
        f'</div><p class="edition-meta">共 {len(columns)} 期</p></section>\n'
        f'<section class="column-index" aria-label="中文圈往期">{rows}</section>\n'
        '<p class="column-subscribe"><a href="/feed-zh.xml">订阅中文圈 RSS ↗</a></p>'
    )


def column_rss_html(c: dict) -> str:
    parts = []
    dek = (c.get("dek") or "").strip()
    if dek:
        parts.append(f"<p><em>{html.escape(dek)}</em></p>")
    parts.append(md_to_html(c.get("body_md") or ""))
    parts.append("<h2>本期相关原帖</h2>")
    parts.append("<ul>")
    for src in c.get("sources") or []:
        url = html.escape(src.get("url") or "", quote=True)
        label = html.escape(f"{src.get('author') or ''} @{src.get('handle') or ''}".strip())
        parts.append(f'<li><a href="{url}">{label}</a></li>')
    parts.append("</ul>")
    parts.append("<p>这是中文圈日刊，不是对单一英文原文的改写。</p>")
    return "\n".join(parts)


def build_column_rss(columns: list[dict]) -> str:
    items = []
    for c in columns:
        link = f"{SITE_URL}{column_url(c)}"
        dt = parse_dt(c)
        full = column_rss_html(c)
        cdata = full.replace("]]>", "]]]]><![CDATA[>")
        items.append(
            "    <item>\n"
            f"      <title>{xml_escape(c['title'])}</title>\n"
            f"      <link>{xml_escape(link)}</link>\n"
            f"      <guid isPermaLink=\"true\">{xml_escape(link)}</guid>\n"
            f"      <pubDate>{format_datetime(dt.astimezone(timezone.utc))}</pubDate>\n"
            "      <author>X News · 乔木</author>\n"
            f"      <description><![CDATA[{cdata}]]></description>\n"
            f"      <content:encoded><![CDATA[{cdata}]]></content:encoded>\n"
            "    </item>"
        )
    now = datetime.now(timezone.utc)
    joined = "\n".join(items)
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<rss version=\"2.0\" xmlns:atom=\"http://www.w3.org/2005/Atom\" xmlns:content=\"http://purl.org/rss/1.0/modules/content/\">\n"
        "  <channel>\n"
        f"    <title>{xml_escape(SITE_NAME)} · 中文圈专栏</title>\n"
        f"    <link>{SITE_URL}/zh</link>\n"
        f"    <description>中文推特圈日刊，按主题整理。这不是对单一英文原文的乔木改写；海外发现请订阅 {SITE_URL}/feed.xml。</description>\n"
        "    <language>zh-CN</language>\n"
        f"    <lastBuildDate>{format_datetime(now)}</lastBuildDate>\n"
        f"    <atom:link href=\"{SITE_URL}/feed-zh.xml\" rel=\"self\" type=\"application/rss+xml\"/>\n"
        f"{joined}\n"
        "  </channel>\n"
        "</rss>\n"
    )


def build() -> None:
    articles = load_articles()
    if not articles:
        raise SystemExit("No articles in content/articles/")

    PUBLIC.mkdir(parents=True, exist_ok=True)
    (PUBLIC / "a").mkdir(exist_ok=True)
    (PUBLIC / "read").mkdir(exist_ok=True)
    (PUBLIC / "static").mkdir(exist_ok=True)
    (PUBLIC / CSS_FILE.lstrip("/")).write_text(CSS, encoding="utf-8")
    (PUBLIC / JS_FILE.lstrip("/")).write_text(JS, encoding="utf-8")
    columns = load_columns()
    discovery_files(PUBLIC, articles, columns)
    (PUBLIC / "app.css").write_text(CSS, encoding="utf-8")
    (PUBLIC / "app.js").write_text(JS, encoding="utf-8")
    (PUBLIC / "feed.xml").write_text(build_rss(articles), encoding="utf-8")
    (PUBLIC / "feed-zh.xml").write_text(build_column_rss(columns), encoding="utf-8")
    (PUBLIC / "articles.json").write_text(
        json.dumps(
            [
                {
                    "id": a["id"],
                    "date": a["date"],
                    "title": a["title"],
                    "dek": a.get("dek"),
                    "url": f"/a/{a['id']}",
                    "source_url": a["source"]["url"],
                    "tags": a.get("tags", []),
                }
                for a in articles
            ],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    latest = ingested_date(articles[0])
    heading = f'''<section class="edition-line"><div><p class="edition-kicker">THE EDIT <span aria-hidden="true">/</span> 近期精选</p><h1 tabindex="-1">看见世界的新想法。</h1><p class="edition-description">创始人的思考，正在发生的 AI。长帖、文章与影像，一起读。</p></div><div class="edition-meta"><span class="edition-label">最新收录</span><time datetime="{html.escape(latest, quote=True)}">{html.escape(latest.replace('-', '.'))}</time><span class="edition-note">乔木选编 · 保留原文与媒体</span></div></section>'''
    home = heading + render_column_band(columns) + discovery_tools(articles) + f'<section class="news-grid" id="news-grid" data-news-grid aria-label="海外发现选刊">{build_feed_items(articles)}</section>' + discovery_empty()
    (PUBLIC / "index.html").write_text(
        shell(f"{SITE_NAME} · 海外发现", home, description=SITE_SUB, active="home", canonical="/"), encoding="utf-8",
    )
    archive = f'''<section class="edition-line"><div><h1 tabindex="-1">全部文章</h1><p>按本站首次收录时间倒序，乔木改写与原文一起保留；原文发布日期单独标注。</p></div><p class="edition-meta">共 {len(articles)} 篇</p></section>''' + discovery_tools(articles, archive=True) + f'<section class="news-grid" id="news-grid" data-news-grid aria-label="全部文章">{build_feed_items(articles)}</section>' + discovery_empty()
    (PUBLIC / "archive.html").write_text(
        shell(f"全部文章 · {SITE_NAME}", archive, active="archive", canonical="/archive"), encoding="utf-8",
    )
    about = f'''<article class="about-copy prose"><h1>关于 {SITE_NAME}</h1><p>从英文世界的创始人长帖、X Articles 与 AI 视频中，挑出值得读的内容，改写成乔木风格的中文。</p><p>每篇都保留已有原文、图片或视频，以及可直接打开的来源链接。中文是改写，不是逐字翻译；视频摘录不等于完整逐字稿，原作以来源页面为准。</p><p>中文选刊由 X News · 乔木整理，保留原作者署名和原始链接；首页与往期按本站首次收录时间排序；页面会同时标明本站收录日与原文发布日。RSS 的 pubDate 仍对应已记录的原作发布时间，不因补录而改写。发现遗漏或需要更正，可通过<a href="https://github.com/joeseesun/xnews/issues" target="_blank" rel="noopener noreferrer">项目问题页</a>反馈。</p><p>每日 08:00（中国标准时间，UTC+8）更新。你可以在网页阅读，也可以<a href="/feed.xml">订阅全文 RSS</a>；RSS 包含中文改写、已保存的原文和媒体，不只提供摘要。</p><p>另有独立的<a href="/zh">中文圈专栏</a>，一天一篇主题日刊，整理中文圈里值得读的帖子。它不进入海外发现的文章流，也不出现在全文 RSS 里。要订阅这一栏，请使用<a href="/feed-zh.xml">中文圈 RSS</a>。该订阅是专栏正文和相关原帖列表，不是「一份英文原文 + 一份中文改写」。</p><p><a href="/archive">全部文章</a> · <a href="https://github.com/joeseesun/xnews" target="_blank" rel="noopener noreferrer">项目源码 ↗</a></p></article>'''
    (PUBLIC / "about.html").write_text(shell(f"关于 · {SITE_NAME}", about, active="about", canonical="/about"), encoding="utf-8")
    (PUBLIC / "404.html").write_text(
        shell(f"未找到 · {SITE_NAME}", '<section class="empty-state"><p>404 / 未找到</p><h1>这篇内容不在这里。</h1><p>链接可能不完整，或内容已经移动。<a href="/">返回选刊</a>，或去<a href="/archive">全部文章</a>找找。</p></section>', active="", canonical="/404"), encoding="utf-8",
    )
    for a in articles:
        (PUBLIC / reader_url(a).lstrip("/")).write_text(reader_document(a), encoding="utf-8")
        (PUBLIC / "a" / f"{a['id']}.html").write_text(
            shell(f"{a['title']} · {SITE_NAME}", render_article(a), description=a.get("dek") or a["title"], active="article", canonical=f"/a/{a['id']}", article=a), encoding="utf-8",
        )

    (PUBLIC / "zh").mkdir(exist_ok=True)
    (PUBLIC / "zh.html").write_text(
        shell(f"中文圈专栏 · {SITE_NAME}", render_column_index(columns), description="中文推特圈日刊，按主题整理，不是对单一英文原文的改写。", active="zh", canonical="/zh"),
        encoding="utf-8",
    )
    for c in columns:
        (PUBLIC / "zh" / f"{c['id']}.html").write_text(
            shell(f"{c['title']} · {SITE_NAME}", render_column(c), description=c.get("dek") or c["title"], active="zh", canonical=column_url(c), article=c),
            encoding="utf-8",
        )

    print(f"Built {len(articles)} articles and {len(columns)} columns → {PUBLIC}")


if __name__ == "__main__":
    build()
