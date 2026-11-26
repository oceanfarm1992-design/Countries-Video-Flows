#!/usr/bin/env python3
"""
Shared platform-caption builder for all three series (country / hook / trending).

Previously each generator carried its own near-identical _write_platform_captions;
this consolidates them into one function and layers deterministic per-day variation
on top (see daily_variation.py) so the hashtags, description wording, and TikTok
search tags differ day to day instead of being a fixed template — a fixed footprint
is itself a bot signal.

TikTok captions always carry #creatorsearchinsights plus exactly one of five
rotating search tags (config variation.tiktok_seo_rotating), per the channel's
TikTok-SEO requirement.

Writes: caption_meta.txt, caption_tiktok.txt, caption_youtube.txt, yt_title.txt
"""
import hashlib
import os
import re
import unicodedata


def _country_hashtag(name: str) -> str:
    """Country-specific hashtag: accent-stripped, lowercase, letters only.
    e.g. "São Tomé and Príncipe" -> "#saotomeandprincipe", "Japan" -> "#japan"."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return "#" + re.sub(r"[^a-z]", "", ascii_name.lower())


def _seed(seed_int, salt):
    h = hashlib.sha256(f"{seed_int}:{salt}".encode("utf-8")).hexdigest()
    return int(h[:8], 16)


def _title_from_hook(hook: str) -> str:
    """Title-case an ALL-CAPS/plain hook for a readable YouTube title. str.title()
    capitalises the letter after an apostrophe ("World'S") — put it back to lower."""
    return re.sub(r"'([A-Z])", lambda m: "'" + m.group(1).lower(), hook.title()).rstrip(".")


def _vary_hashtags(pool_str: str, seed_int, salt, keep: int, exclude=()) -> str:
    """Deterministically pick and reorder a subset of `keep` hashtags from a pool
    string, so the tag set differs per day without authoring many static variants.
    Order is shuffled by the seed too. Preserves the original tags (no invented
    ones). If the pool has <= keep tags, returns them in a seeded order.

    `exclude` drops tags that are managed elsewhere in the caption (the TikTok SEO
    block), so the pool can't re-emit one and produce a duplicate hashtag."""
    tags = [t for t in pool_str.split()
            if t.startswith("#") and t.lower() not in exclude]
    if not tags:
        return pool_str
    # Deterministic shuffle: sort by a per-tag hash salted with the day seed.
    ordered = sorted(tags, key=lambda t: _seed(seed_int, f"{salt}:{t}"))
    n = min(keep, len(ordered)) if keep else len(ordered)
    return " ".join(ordered[:n])


# Per-series caption voice. subscribe_lines / fb_questions are small pools rotated
# by the day seed so the description wording varies while keeping each series' tone.
SERIES_COPY = {
    "india_rising": {
        "yt_emoji": "📈",
        "tt_suffix": "🇮🇳📈",
        "subscribe_lines": [
            "Subscribe to watch India rise, one chart at a time. 🇮🇳",
            "Follow for India's progress in real numbers. 🇮🇳",
            "India, year by year, in real data. Hit subscribe. 🇮🇳",
        ],
        "fb_questions": [
            "Did this surprise you? Tell us below! 👇",
            "Which number should we chart next? Comment below! 👇",
            "How has this changed where you live? Let us know! 👇",
        ],
    },
    "india_untold": {
        "yt_emoji": "🇮🇳",
        "tt_suffix": "🇮🇳🔥",
        "subscribe_lines": [
            "Subscribe for the India you never knew! 🇮🇳",
            "Follow along: a hidden corner of India every day. 🇮🇳",
            "New untold place in India, every day. Hit subscribe. 🇮🇳",
        ],
        "fb_questions": [
            "Have you been here? Tell us in the comments! 👇",
            "Which hidden place in India should we show next? Comment below! 👇",
            "Did you know this place was in India? Let us know! 👇",
        ],
    },
    "country": {
        "yt_emoji": "🌍",
        "tt_suffix": "🌍",
        "subscribe_lines": [
            "Subscribe for a new country every day! 🌏",
            "Follow along — a new country every single day. 🌏",
            "New country, every day. Hit subscribe. 🌏",
        ],
        "fb_questions": [
            "Which fact surprised you the most? Drop it in the comments! 👇",
            "Had you heard any of these before? Let us know below! 👇",
            "What would you add about this country? Comment below! 👇",
        ],
    },
    "hook": {
        "yt_emoji": "🌍",
        "tt_suffix": "👀",
        "subscribe_lines": [
            "Subscribe for more hidden stories from around the world! 🌏",
            "Follow for more things you never knew about the world. 🌏",
            "More hidden gems every week — subscribe. 🌏",
        ],
        "fb_questions": [
            "Did you know this? Drop a comment below! 👇",
            "Bet this surprised you — tell us below! 👇",
            "Ever heard of this before? Let us know! 👇",
        ],
    },
    "trending": {
        "yt_emoji": "🌍",
        "tt_suffix": "📰",
        "subscribe_lines": [
            "Subscribe for daily trending stories from around the world! 🌏",
            "Follow for what's trending around the world each day. 🌏",
            "The world's daily headlines, in under a minute — subscribe. 🌏",
        ],
        "fb_questions": [
            "Did you catch this? Let us know below! 👇",
            "Following this story? Share your take below! 👇",
            "What do you make of this? Comment below! 👇",
        ],
    },
    "geography": {
        "yt_emoji": "🗺️",
        "tt_suffix": "🗺️",
        "subscribe_lines": [
            "Subscribe for a new geography explainer every day! 🌏",
            "Follow for more of the world's geography, explained. 🌏",
            "The world's geography, one country at a time — subscribe. 🌏",
        ],
        "fb_questions": [
            "Did you know this about the map? Let us know below! 👇",
            "What's the geography like where you live? Tell us below! 👇",
            "Which part surprised you most? Comment below! 👇",
        ],
    },
    "worlddata": {
        "yt_emoji": "🚩",
        "tt_suffix": "📊",
        "subscribe_lines": [
            "Subscribe for more flags and stats from around the world! 🌏",
            "Follow for the numbers behind every country. 🌏",
            "A new flag or stat every day — subscribe. 🌏",
        ],
        "fb_questions": [
            "Did you know this stat? Let us know below! 👇",
            "What does your flag mean? Tell us below! 👇",
            "Guess this one right? Comment below! 👇",
        ],
    },
    "comparison": {
        "yt_emoji": "⚔️",
        "tt_suffix": "⚔️",
        "subscribe_lines": [
            "Subscribe for a new country comparison every day! 🌏",
            "Follow for more head-to-head country stats. 🌏",
            "Two countries, one comparison, every day — subscribe. 🌏",
        ],
        "fb_questions": [
            "Which country surprised you more? Let us know below! 👇",
            "Did the numbers match what you expected? Comment below! 👇",
            "Who do you think wins overall? Tell us below! 👇",
        ],
    },
    "rankings": {
        "yt_emoji": "🏆",
        "tt_suffix": "🏆",
        "subscribe_lines": [
            "Subscribe for a new country ranking every day! 🌏",
            "Follow for more world rankings, countdown style. 🌏",
            "A new top countries list every day — subscribe. 🌏",
        ],
        "fb_questions": [
            "Where does your country rank? Let us know below! 👇",
            "Any surprises in this list? Comment below! 👇",
            "Did your country make the cut? Tell us below! 👇",
        ],
    },
    "report_card": {
        "yt_emoji": "📝",
        "tt_suffix": "📝",
        "subscribe_lines": [
            "Subscribe: a new country gets its report card every week! 🌏",
            "Follow to see which country we grade next. 🌏",
            "Real grades from real data, every week — subscribe. 🌏",
        ],
        "fb_questions": [
            "Do you agree with these grades? Tell us below! 👇",
            "Which country should we grade next? Comment below! 👇",
            "What grade would your country get? Let us know! 👇",
        ],
    },
    "india_report": {
        "yt_emoji": "📝",
        "tt_suffix": "🇮🇳📝",
        "subscribe_lines": [
            "Subscribe for India's progress in real numbers. 🇮🇳",
            "Follow for India's story, told with real data. 🇮🇳",
        ],
        "fb_questions": [
            "Which subject surprised you most? Tell us below! 👇",
            "What should India's next report card include? Comment below! 👇",
        ],
    },
    # Worst-of countdowns (most corrupt, highest murder rates, ...): no trophy and no
    # "make the cut" -- these are hard facts about real people's lives.
    "worst": {
        "yt_emoji": "📊",
        "tt_suffix": "📊",
        "subscribe_lines": [
            "Subscribe for real world data, explained. 🌏",
            "Follow for more world rankings from real data. 🌏",
            "Hard numbers about our world, every week — subscribe. 🌏",
        ],
        "fb_questions": [
            "Did anything in this data surprise you? Let us know below! 👇",
            "What do you think drives these numbers? Comment below! 👇",
            "What would you like us to rank next? Tell us below! 👇",
        ],
    },
}


def _pick(pool, seed_int, salt):
    return pool[_seed(seed_int, salt) % len(pool)]


def _tiktok_seo_tags(config, seed_int, data_series=False):
    """#creatorsearchinsights (always) + exactly one rotating search tag."""
    variation = config.get("variation", {})
    required = variation.get("tiktok_seo_required", "#creatorsearchinsights")
    rotating = (data_series and variation.get("tiktok_seo_rotating_data")) or variation.get("tiktok_seo_rotating", [])
    if not rotating:
        return required
    chosen = rotating[_seed(seed_int, "ttseo") % len(rotating)]
    return f"{required} {chosen}"


DATA_SERIES = {"rankings", "worst", "comparison", "india_rising", "report_card", "india_report"}


def _dedupe_tags(text: str) -> str:
    """Drop repeated hashtags, ignoring case ("#india" and "#India" are one tag)."""
    seen, out = set(), []
    for tag in text.split():
        if tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return " ".join(out)


def _india_captions(copy, hook_title, hashtags, keywords, sources, subscribe, fb_question,
                    seed_int, extra_tags):
    """Short descriptions for the India channel: the title, one line of search keywords,
    the key figure (data videos), the source with one link, and hashtags. The footage
    step adds its credits as one short line above the hashtags."""
    kw = " · ".join(keywords[:6])
    extra_tags = f"#India {extra_tags}"  # always first: YouTube shows the first three above the title
    figure, credit, link = "", "", ""
    if sources:
        lines = sources.get("lines") or []
        if lines and sources.get("compact_figure", True):
            figure = f"{lines[0]} → {lines[-1]}" if len(lines) > 1 else lines[0]
        credit = sources["credit"]
        link = (sources.get("link") or "").split("\n")[0]
    src = "\n".join(x for x in (figure, credit, link) if x)
    yt_tags = _dedupe_tags(f"{extra_tags} {_vary_hashtags(hashtags.get('youtube', ''), seed_int, 'yt', keep=7)}")
    fb_tags = _dedupe_tags(f"{extra_tags} {_vary_hashtags(hashtags.get('facebook', ''), seed_int, 'fb', keep=5)}")
    tt_tags = _dedupe_tags(f"{extra_tags} {_vary_hashtags(hashtags.get('tiktok', ''), seed_int, 'tt', keep=6)}")
    yt_desc = "\n".join(x for x in (f"{copy['yt_emoji']} {hook_title}", kw, "", src, "", subscribe, yt_tags)
                        if x is not None)
    fb_cap = "\n".join(x for x in (f"{copy['yt_emoji']} {hook_title}", fb_question, " · ".join(keywords[:4]), credit, fb_tags) if x)
    tt_cap = "\n".join(x for x in (f"{hook_title} {copy['tt_suffix']}", f"{tt_tags} #creatorsearchinsights") if x)
    return yt_desc, fb_cap, tt_cap


def write_platform_captions(series, country, hook, config, out_dir, seed_int, sources=None,
                            keywords=None, extra_tags=""):
    """Build and write the four platform caption files for `series`, applying
    deterministic per-day variation keyed by `seed_int` (the day number).

    sources: for the data series, the proof behind every number --
    {"lines": [the full list / every figure, as shown in the video],
     "credit": "Source: <publisher>, <dataset> (<edition>)", "link": url}.
    YouTube gets all of it; Facebook and TikTok get the one-line credit.

    India series (india_*) get short descriptions instead: `keywords` (search phrases,
    also written to yt_tags.txt as the YouTube tags) and `extra_tags` (topic hashtags,
    e.g. the place or the measure) are used there."""
    copy = SERIES_COPY.get(series, SERIES_COPY["country"])
    data_series = series in DATA_SERIES
    # rankings/worst-of/comparison are data videos: travel tags (#traveltok,
    # #amazingplaces) misdescribe them, so they use their own pool when configured
    hashtags = config.get("hashtags_data", {}) if data_series and config.get("hashtags_data") \
        else config.get("hashtags", {})
    name = country["name"]
    specialty = country.get("specialty", "")
    facts = country.get("facts", [])
    ctag = _country_hashtag(name)
    first_fact = facts[0] if facts else specialty

    india = series.startswith("india_")
    # India titles are written in natural case ("GDP", "vs"); title-casing broke them
    hook_title = hook.strip().rstrip(".") if india else _title_from_hook(hook)
    max_hook = 91  # reserve 8 chars for " #Shorts"; hard limit 100
    if len(hook_title) > max_hook:
        hook_title = hook_title[:max_hook].rsplit(" ", 1)[0] + "…"
    yt_title = f"{hook_title} #Shorts"

    subscribe = _pick(copy["subscribe_lines"], seed_int, "sub")
    fb_question = _pick(copy["fb_questions"], seed_int, "fbq")

    # Vary hashtag subsets per day (country tag always prepended separately).
    yt_tags = _vary_hashtags(hashtags.get("youtube", ""), seed_int, "yt", keep=8)
    fb_tags = _vary_hashtags(hashtags.get("facebook", ""), seed_int, "fb", keep=6)

    # The SEO block owns #creatorsearchinsights and the five rotating tags. Some of
    # those also live in the general TikTok pool, so exclude them there — otherwise a
    # caption can carry two rotating tags (or the same tag twice, which reads as spam).
    variation = config.get("variation", {})
    seo_managed = {variation.get("tiktok_seo_required", "#creatorsearchinsights").lower()}
    seo_managed.update(t.lower() for t in variation.get("tiktok_seo_rotating", []))
    seo_managed.update(t.lower() for t in variation.get("tiktok_seo_rotating_data", []))
    tt_tags = _vary_hashtags(hashtags.get("tiktok", ""), seed_int, "tt", keep=8,
                             exclude=seo_managed)
    tt_seo = _tiktok_seo_tags(config, seed_int, data_series)

    # Country series historically led its description with the specialty; hook &
    # trending lead with the generated hook title. Preserve that distinction.
    lead = specialty if series == "country" else hook_title

    if sources:
        # the proof: every figure from the video, where it comes from, and a link
        proof = "\n".join(sources["lines"])
        link = f"\n{sources['link']}" if sources.get("link") else ""
        heading = sources.get("heading", "📊 The data in this video:")
        yt_body = f"{heading}\n{proof}\n\n{sources['credit']}{link}\n\n"
        fb_credit = f"{sources['credit']}\n\n"
        tt_credit = f"{sources['credit']}\n\n"
    else:
        yt_body, fb_credit, tt_credit = f"Did you know? {first_fact}\n\n", "", ""
    yt_desc = (
        f"{name} {copy['yt_emoji']} {lead}\n\n"
        f"{yt_body}"
        f"{subscribe}\n\n"
        f"{ctag} {yt_tags}"
    )
    fb_cap = (
        f"{copy['yt_emoji']} {name} — {lead}\n\n"
        f"{fb_question}\n\n"
        f"{fb_credit}"
        f"{ctag} {fb_tags}"
    )
    tt_cap = (
        f"{lead} {copy['tt_suffix']}\n\n"
        f"{tt_credit}"
        f"{ctag} {tt_seo} {tt_tags}"
    )

    if india:
        yt_desc, fb_cap, tt_cap = _india_captions(copy, hook_title, hashtags, keywords or [], sources,
                                                  subscribe, fb_question, seed_int, extra_tags)
        plain = [t.lstrip("#") for t in yt_desc.split() if t.startswith("#") and len(t) > 1]
        tags = list(dict.fromkeys([*(keywords or []), *plain]))
        with open(os.path.join(out_dir, "yt_tags.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(tags[:20]) + "\n")

    files = {
        "caption_meta.txt": fb_cap,
        "caption_tiktok.txt": tt_cap,
        "caption_youtube.txt": yt_desc,
        "yt_title.txt": yt_title[:100],
    }
    for fname, content in files.items():
        with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
            fh.write(content.strip() + "\n")
