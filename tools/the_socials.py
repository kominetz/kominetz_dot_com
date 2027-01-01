import requests
from datetime import datetime, timedelta
from html import unescape, escape
import re
from xml.etree import ElementTree
import os
import webbrowser
import argparse
import sys
from urllib.parse import urlsplit, parse_qs
from difflib import SequenceMatcher

# --- Configuration ---
MASTODON_INSTANCE = "https://jawns.club"
MASTODON_ACCOUNTS = [ ]
BLUESKY_HANDLE = "kominetz.bsky.social"
BLOG_FEEDS = [
    {"name": "theCoreFiles", "url": "https://www.thecorefiles.com/feed/"},
    {"name": "theTmpFiles", "url": "https://www.thetmpfiles.com/feed/"},
]
MAX_CHARS = 128
BLOG_DOMAINS = ["thecorefiles.com", "thetmpfiles.com"]

# --- Shared session ---
session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
})


def parse_quarter(q_str):
    match = re.match(r'^(\d{4})Q([1-4])$', q_str, re.IGNORECASE)
    if not match:
        raise argparse.ArgumentTypeError(f"Invalid quarter format: '{q_str}'. Expected format: 2026Q1")
    year = int(match.group(1))
    quarter = int(match.group(2))
    start_month = (quarter - 1) * 3 + 1
    end_month = start_month + 2
    if end_month == 12:
        end_date = datetime(year, 12, 31, 23, 59, 59)
    else:
        end_date = datetime(year, end_month + 1, 1) - timedelta(seconds=1)
    start_date = datetime(year, start_month, 1)
    return start_date, end_date


def parse_year(y_str):
    match = re.match(r'^(\d{4})$', y_str)
    if not match:
        raise argparse.ArgumentTypeError(f"Invalid year format: '{y_str}'. Expected a four-digit year, e.g. 2026")
    year = int(match.group(1))
    return datetime(year, 1, 1), datetime(year, 12, 31, 23, 59, 59)


def parse_iso_date(d_str):
    try:
        return datetime.strptime(d_str, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid date format: '{d_str}'. Expected format: YYYY-MM-DD")


def parse_args():
    parser = argparse.ArgumentParser(description="Generate a periodic activity summary in HTML.")

    range_group = parser.add_mutually_exclusive_group(required=True)
    range_group.add_argument(
        "-q", "--quarter",
        type=str,
        default=None,
        help="Quarter to summarize, e.g. 2026Q1"
    )
    range_group.add_argument(
        "-d", "--date-range",
        nargs=2,
        metavar=("START", "END"),
        default=None,
        help="Explicit date range as two ISO dates, e.g. 2026-01-01 2026-03-31"
    )
    range_group.add_argument(
        "-y", "--year",
        type=str,
        default=None,
        help="Full year to summarize, e.g. 2026"
    )

    parser.add_argument(
        "-s", "--summarize",
        action="store_true",
        default=False,
        help="Truncate social media posts to 128 characters. Default is full text."
    )
    args = parser.parse_args()

    if args.date_range:
        q_start = parse_iso_date(args.date_range[0])
        q_end = parse_iso_date(args.date_range[1]).replace(hour=23, minute=59, second=59)
        timespan_arg = f"{args.date_range[0]} {args.date_range[1]}"
        if q_start > q_end:
            parser.error(f"Start date {args.date_range[0]} is after end date {args.date_range[1]}.")
    elif args.quarter:
        q_start, q_end = parse_quarter(args.quarter)
        timespan_arg = args.quarter
    elif args.year:
        q_start, q_end = parse_year(args.year)
        timespan_arg = args.year

    return q_start, q_end, args.summarize, timespan_arg


def truncate_post(text, max_len=MAX_CHARS):
    text = text.strip().replace("\n", " ")
    if len(text) <= max_len:
        return text
    truncated = text[:max_len]
    last_space = truncated.rfind(" ")
    if last_space > 0:
        truncated = truncated[:last_space]
    return truncated.rstrip() + "..."


def strip_html(html_text):
    text = re.sub(r'<br\s*/?>', ' ', html_text)
    text = re.sub(r'<[^>]+>', '', text)
    return unescape(text).strip()


def linkify_urls(text):
    url_pattern = re.compile(r'(https?://[^\s<>\]\)]+)')

    def replace(match):
        raw_url = match.group(1)
        display_url = canonicalize_url(raw_url)
        if display_url.startswith("youtube:"):
            label = "[YouTube]"
        else:
            host = urlsplit(raw_url).netloc.lower()
            if host.startswith("www."):
                host = host[4:]
            if host.startswith("m."):
                host = host[2:]
            label = f"[{host or raw_url}]"
        return f'<a href="{raw_url}" target="_blank" rel="noopener noreferrer">{label}</a>'

    return url_pattern.sub(replace, text)


def contains_blog_link(text):
    return any(domain in text for domain in BLOG_DOMAINS)


def expand_bluesky_links(text, facets):
    if not facets:
        return text

    text_bytes = text.encode("utf-8")
    pieces = []
    cursor = 0

    for facet in sorted(facets, key=lambda item: item.get("index", {}).get("byteStart", 0)):
        index = facet.get("index", {})
        start = index.get("byteStart")
        end = index.get("byteEnd")
        if start is None or end is None or start < cursor or end > len(text_bytes):
            continue

        pieces.append(text_bytes[cursor:start].decode("utf-8"))

        link_uri = None
        for feature in facet.get("features", []):
            if feature.get("$type") == "app.bsky.richtext.facet#link":
                link_uri = feature.get("uri")
                break

        if link_uri:
            pieces.append(link_uri)
        else:
            pieces.append(text_bytes[start:end].decode("utf-8"))

        cursor = end

    pieces.append(text_bytes[cursor:].decode("utf-8"))
    return "".join(pieces)


URL_PATTERN = re.compile(r'((?:https?://|www\.|[a-z0-9.-]+\.[a-z]{2,}/)[^\s<>\]\)]+)', re.IGNORECASE)
TRACKING_QUERY_KEYS = {"si", "fbclid", "gclid", "igshid", "mc_cid", "mc_eid"}


def canonicalize_url(raw_url):
    cleaned = raw_url.strip().strip(".,;:!?)]}\"'")
    if not cleaned:
        return ""

    if not re.match(r'^[a-z][a-z0-9+.-]*://', cleaned, re.IGNORECASE):
        cleaned = f"https://{cleaned}"

    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return ""

    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]

    path = parts.path.rstrip("/")
    query = parse_qs(parts.query, keep_blank_values=False)

    if host in {"youtu.be", "youtube.com"}:
        video_id = ""
        if host == "youtu.be":
            video_id = path.lstrip("/").split("/")[0]
        elif path == "/watch":
            video_id = (query.get("v") or [""])[0]
        elif path.startswith("/shorts/"):
            bits = path.split("/")
            if len(bits) >= 3:
                video_id = bits[2]
        if video_id:
            return f"youtube:{video_id}"

    filtered_params = []
    for key, values in query.items():
        key_l = key.lower()
        if key_l.startswith("utm_") or key_l in TRACKING_QUERY_KEYS:
            continue
        for value in values:
            filtered_params.append((key_l, value))
    filtered_params.sort()

    canonical = f"{host}{path.lower()}"
    if filtered_params:
        param_str = "&".join(f"{k}={v}" for k, v in filtered_params)
        canonical = f"{canonical}?{param_str}"

    return canonical


def extract_canonical_urls(text):
    return {canonicalize_url(raw) for raw in URL_PATTERN.findall(text)} - {""}


def normalize_post_text(text):
    text = unescape(text)
    text = text.replace("—", "-").replace("–", "-").replace("…", "")
    text = URL_PATTERN.sub(" ", text)
    text = re.sub(r'\.{3,}$', '', text.strip())
    text = re.sub(r'[^a-z0-9\s]', ' ', text.lower())
    return re.sub(r'\s+', ' ', text).strip()


def is_truncation_match(a_text, b_text, min_prefix=80):
    if not a_text or not b_text:
        return False
    shorter, longer = (a_text, b_text) if len(a_text) <= len(b_text) else (b_text, a_text)
    return len(shorter) >= min_prefix and longer.startswith(shorter)


def is_duplicate_social_post(post_a, post_b):
    text_a = normalize_post_text(post_a["full_text"])
    text_b = normalize_post_text(post_b["full_text"])
    if not text_a or not text_b:
        return False

    urls_a = extract_canonical_urls(post_a["full_text"])
    urls_b = extract_canonical_urls(post_b["full_text"])
    shared_url = bool(urls_a and urls_b and urls_a.intersection(urls_b))

    if is_truncation_match(text_a, text_b):
        return True

    head_a = text_a[:180]
    head_b = text_b[:180]
    similarity = SequenceMatcher(None, head_a, head_b).ratio()

    if shared_url and similarity >= 0.72:
        return True
    if similarity >= 0.92:
        return True

    return False


def format_date_range_label(q_start, q_end):
    # Check for full year
    if (q_start.month == 1 and q_start.day == 1 and
            q_end.month == 12 and q_end.day == 31 and
            q_start.year == q_end.year):
        return str(q_start.year)
    # Check for quarter
    if q_start.day == 1 and q_start.month in (1, 4, 7, 10):
        quarter_num = (q_start.month - 1) // 3 + 1
        quarter_end_month = q_start.month + 2
        if quarter_end_month == 12:
            expected_end = datetime(q_start.year, 12, 31, 23, 59, 59)
        else:
            expected_end = datetime(q_start.year, quarter_end_month + 1, 1) - timedelta(seconds=1)
        if q_end.date() == expected_end.date():
            return f"Q{quarter_num} {q_start.year}"
    return f"{q_start.strftime('%d %b %Y')} - {q_end.strftime('%d %b %Y')}"


# --- Blogs (RSS) ---
def fetch_blog_posts(q_start, q_end):
    posts = []
    for blog in BLOG_FEEDS:
        r = session.get(blog["url"])
        r.raise_for_status()
        root = ElementTree.fromstring(r.content)

        for item in root.iter("item"):
            title = item.findtext("title", "")
            link = item.findtext("link", "")
            pub_date_str = item.findtext("pubDate", "")
            description = item.findtext("description", "")

            try:
                created = datetime.strptime(pub_date_str.strip(), "%a, %d %b %Y %H:%M:%S %z").replace(tzinfo=None)
            except ValueError:
                try:
                    created = datetime.strptime(pub_date_str.strip(), "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=None)
                except ValueError:
                    continue

            if q_start <= created <= q_end:
                summary = strip_html(description)
                sentences = re.split(r'(?<=[.!?])\s+', summary)
                short_summary = " ".join(sentences[:2])
                if len(sentences) > 2:
                    short_summary = short_summary.rstrip(".") + "."

                posts.append({
                    "date": created,
                    "date_str": created.strftime("%d %b %Y"),
                    "title": title,
                    "summary": short_summary,
                    "url": link,
                    "source": blog["name"],
                })
    posts.sort(key=lambda p: p["date"])
    return posts


# --- Mastodon ---
def fetch_mastodon_posts(q_start, q_end, summarize):
    all_posts = []

    for account in MASTODON_ACCOUNTS:
        username = account["username"]
        account_end_date = account["end_date"]

        if account_end_date and q_start > account_end_date:
            print(f"  Skipping @{username} (date range starts after account end date)")
            continue

        effective_start = q_start
        effective_end = min(q_end, account_end_date) if account_end_date else q_end

        r = session.get(f"{MASTODON_INSTANCE}/api/v1/accounts/lookup", params={"acct": username})
        r.raise_for_status()
        account_id = r.json()["id"]

        posts = []
        max_id = None
        while True:
            params = {"limit": 40, "exclude_replies": True, "exclude_reblogs": True}
            if max_id:
                params["max_id"] = max_id
            r = session.get(f"{MASTODON_INSTANCE}/api/v1/accounts/{account_id}/statuses", params=params)
            r.raise_for_status()
            batch = r.json()
            if not batch:
                break
            for post in batch:
                created = datetime.fromisoformat(post["created_at"].replace("Z", "+00:00")).replace(tzinfo=None)
                if created < effective_start:
                    print(f"  Found {len(posts)} Mastodon post(s) from @{username}")
                    all_posts.extend(posts)
                    posts = []
                    break
                if created <= effective_end:
                    raw_text = strip_html(post["content"])
                    url = post["url"]
                    has_image = bool(post.get("media_attachments") and
                                     any(a.get("type") == "image" for a in post["media_attachments"]))
                    if not contains_blog_link(raw_text):
                        display_text = truncate_post(raw_text) if summarize else raw_text.strip()
                        posts.append({
                            "date": created,
                            "date_str": created.strftime("%d %b %Y"),
                            "text": display_text,
                            "full_text": raw_text,
                            "url": url,
                            "has_image": has_image,
                            "source": "Mastodon",
                        })
            else:
                max_id = batch[-1]["id"]
                continue
            break

        if posts:
            print(f"  Found {len(posts)} Mastodon post(s) from @{username}")
            all_posts.extend(posts)

    all_posts.sort(key=lambda p: p["date"])
    return all_posts


# --- Bluesky ---
def fetch_bluesky_posts(q_start, q_end, summarize):
    r = session.get(
        "https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile",
        params={"actor": BLUESKY_HANDLE},
    )
    r.raise_for_status()
    did = r.json()["did"]

    posts = []
    cursor = None
    while True:
        params = {"actor": did, "limit": 50, "filter": "posts_no_replies"}
        if cursor:
            params["cursor"] = cursor
        r = session.get(
            "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed", params=params
        )
        r.raise_for_status()
        data = r.json()
        for item in data.get("feed", []):
            post = item["post"]
            created = datetime.fromisoformat(
                post["record"]["createdAt"].replace("Z", "+00:00")
            ).replace(tzinfo=None)
            if created < q_start:
                posts.sort(key=lambda p: p["date"])
                return posts
            if created <= q_end:
                raw_text = expand_bluesky_links(
                    post["record"].get("text", ""),
                    post["record"].get("facets", []),
                )
                rkey = post["uri"].split("/")[-1]
                url = f"https://bsky.app/profile/{BLUESKY_HANDLE}/post/{rkey}"

                embed = post["record"].get("embed", {})
                embed_type = embed.get("$type", "")
                has_image = embed_type in ("app.bsky.embed.images", "app.bsky.embed.images#main")
                if not has_image and embed_type in ("app.bsky.embed.recordWithMedia", "app.bsky.embed.recordWithMedia#main"):
                    media = embed.get("media", {})
                    has_image = media.get("$type", "") in ("app.bsky.embed.images", "app.bsky.embed.images#main")

                # Jetpack Social puts the blog URL in the link card, not in the post text.
                external = embed.get("external") or embed.get("media", {}).get("external", {})
                card_url = external.get("uri", "")

                if not contains_blog_link(raw_text) and not contains_blog_link(card_url):
                    posts.append({
                        "date": created,
                        "date_str": created.strftime("%d %b %Y"),
                        "text": raw_text.strip(),
                        "full_text": raw_text,
                        "url": url,
                        "has_image": has_image,
                        "source": "Bluesky",
                    })
        cursor = data.get("cursor")
        if not cursor:
            break
    posts.sort(key=lambda p: p["date"])
    return posts


def deduplicate_bluesky(mastodon_posts, bluesky_posts):
    deduplicated = []
    for bluesky_post in bluesky_posts:
        is_duplicate = any(
            is_duplicate_social_post(mastodon_post, bluesky_post)
            for mastodon_post in mastodon_posts
        )
        if not is_duplicate:
            deduplicated.append(bluesky_post)
    return deduplicated


def build_html(blog_posts, social_posts, label, timespan_arg):
    html = []
    feed_title = f"The Feed {timespan_arg}".strip()
    html.append(f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{escape(feed_title)}</title>
<style>
  body {{ font-family: Arial, Helvetica, sans-serif; font-size: 14px; color: #333; max-width: 800px; margin: 20px auto; }}
  h1 {{ font-size: 22px; border-bottom: 2px solid #333; padding-bottom: 6px; }}
  h2 {{ font-size: 18px; color: #555; margin-top: 28px; }}
    p {{ margin: 0 0 12px; }}
  a {{ color: #1a73e8; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .date {{ font-weight: bold; }}
    .source {{ color: #888; font-style: italic; font-size: 13px; }}
        .summary {{ display: inline; color: #555; }}
        .post-text {{ display: inline; }}
        .post-link {{ display: inline; }}
</style>
</head>
<body>
""")

    html.append(f"<h1>{escape(feed_title)}</h1>")

    # Blog Posts
    html.append("<h2>The Blogs</h2>")
    if blog_posts:
        for p in blog_posts:
            html.append(
                f'<p class="blog-item">'
                f'<a href="{escape(p["url"])}" target="_blank" rel="noopener noreferrer">{escape(p["title"])}</a> '
                f'<span class="source">({escape(p["source"])})</span><br>'
                f'<span class="date">{escape(p["date_str"])}</span> &mdash; '
                f'<span class="summary">{escape(p["summary"])}</span>'
                f'</p>'
            )
    else:
        html.append("<p>No blog posts found for this period.</p>")

    # Social Media
    html.append("<h2>The Socials</h2>")
    if social_posts:
        for p in social_posts:
            platform = p["source"]
            link_text = f"Original Post On {platform} With Picture" if p.get("has_image") else f"Original Post On {platform}"

            escaped_text = escape(p["text"]).replace("\n", "<br>")
            linkified_text = linkify_urls(escaped_text)

            html.append(
                f'<p class="social-item">'
                f'<span class="date">{escape(p["date_str"])}</span> '
                f'&mdash; '
                f'<span class="post-text">{linkified_text}</span><br>'
                f'<a class="post-link" href="{escape(p["url"])}" target="_blank" rel="noopener noreferrer">&mdash; {escape(link_text)}</a>'
                f'</p>'
            )
    else:
        html.append("<p>No social media posts found for this period.</p>")

    html.append("</body></html>")
    return "\n".join(html)


# --- Main ---
if __name__ == "__main__":
    q_start, q_end, summarize, timespan_arg = parse_args()
    label = format_date_range_label(q_start, q_end)

    print(f"Fetching activity for {label}...")

    blog_posts = fetch_blog_posts(q_start, q_end)
    print(f"  Found {len(blog_posts)} blog post(s)")

    mastodon_posts = fetch_mastodon_posts(q_start, q_end, summarize)
    total_mastodon = len(mastodon_posts)

    bluesky_posts = fetch_bluesky_posts(q_start, q_end, summarize)
    pre_dedup = len(bluesky_posts)
    bluesky_posts = deduplicate_bluesky(mastodon_posts, bluesky_posts)
    print(f"  Found {pre_dedup} Bluesky post(s), {pre_dedup - len(bluesky_posts)} duplicate(s) removed")

    all_social = mastodon_posts + bluesky_posts
    all_social.sort(key=lambda p: p["date"])

    html_content = build_html(blog_posts, all_social, label, timespan_arg)

    output_file = f"thesocials_{q_start.strftime('%Y%m%d')}_{q_end.strftime('%Y%m%d')}.html"
    output_path = os.path.abspath(output_file)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"Summary written to: {output_path}")
    webbrowser.open(f"file:///{output_path}")
