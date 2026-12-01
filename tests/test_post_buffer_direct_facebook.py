"""Main-channel Facebook goes straight to the Page (MAIN_FACEBOOK_*); Buffer keeps TikTok."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import post_buffer  # noqa: E402
import post_facebook as fb  # noqa: E402


@pytest.fixture
def calls(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(fb.Page, "use_page_token", lambda self: False)
    monkeypatch.setattr(fb.Page, "post_reel", lambda self, url, cap: seen.append(("reel", url, cap)) or "r1")
    monkeypatch.setattr(fb, "post_video", lambda page, url, title, cap: seen.append(("video", url, title)) or "v1")
    monkeypatch.setattr(fb, "post_photo", lambda page, url, cap: seen.append(("photo", url, cap)) or "p1")
    monkeypatch.setattr(post_buffer, "create_post",
                        lambda token, ch, cap, url, meta, image_url=None: seen.append(("buffer", ch)) or (True, "b1"))
    (tmp_path / "cap.txt").write_text("caption", encoding="utf-8")
    (tmp_path / "title.txt").write_text("Title", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for k in ("BUFFER_API_KEY", "BUFFER_FACEBOOK_CHANNEL_ID", "BUFFER_TIKTOK_CHANNEL_ID",
              "MAIN_FACEBOOK_PAGE_ID", "MAIN_FACEBOOK_PAGE_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    return seen


def _run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["post_buffer.py", "--caption-facebook", "cap.txt",
                                      "--caption-tiktok", "cap.txt", "--title-file", "title.txt", *args])
    with pytest.raises(SystemExit) as exc:
        post_buffer.main()
        raise SystemExit(0)
    return exc.value.code or 0


def test_reel_goes_direct_and_tiktok_through_buffer(calls, monkeypatch):
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_ID", "1")
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_TOKEN", "t")
    monkeypatch.setenv("BUFFER_API_KEY", "k")
    monkeypatch.setenv("BUFFER_FACEBOOK_CHANNEL_ID", "fb-in-buffer")
    monkeypatch.setenv("BUFFER_TIKTOK_CHANNEL_ID", "tt")
    assert _run(monkeypatch, "--video-url", "https://m/v.mp4") == 0
    assert calls == [("reel", "https://m/v.mp4", "caption"), ("buffer", "tt")]


def test_long_form_and_chart_use_video_and_photo_posts(calls, monkeypatch):
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_ID", "1")
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_TOKEN", "t")
    assert _run(monkeypatch, "--video-url", "https://m/l.mp4", "--platforms", "facebook",
                "--facebook-type", "post") == 0
    assert _run(monkeypatch, "--image-url", "https://m/c.jpg") == 0
    assert calls == [("video", "https://m/l.mp4", "Title"), ("photo", "https://m/c.jpg", "caption")]


def test_direct_failure_fails_the_step_even_without_buffer(calls, monkeypatch):
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_ID", "1")
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_TOKEN", "t")

    def boom(self, url, cap):
        raise fb.FacebookError("HTTP 400")
    monkeypatch.setattr(fb.Page, "post_reel", boom)
    assert _run(monkeypatch, "--video-url", "https://m/v.mp4") == 1


def test_without_page_keys_buffer_posts_facebook_as_before(calls, monkeypatch):
    monkeypatch.setenv("BUFFER_API_KEY", "k")
    monkeypatch.setenv("BUFFER_FACEBOOK_CHANNEL_ID", "fb-in-buffer")
    monkeypatch.setattr(post_buffer, "resolve_tiktok_channel", lambda token, org=None: "t1")
    assert _run(monkeypatch, "--video-url", "https://m/v.mp4") == 0
    assert calls == [("buffer", "fb-in-buffer"), ("buffer", "t1")]


def test_youtube_sign_in_keys_match_what_the_workflows_read():
    import authorize_youtube_modal as auth
    main = auth.secret_values("main", "cid", "cs", "rt")
    assert main == {"YOUTUBE_CLIENT_ID": "cid", "YOUTUBE_CLIENT_SECRET": "cs", "YOUTUBE_REFRESH_TOKEN": "rt",
                    "YOUTUBE_ANALYTICS_REFRESH_TOKEN": "rt"}
    assert set(auth.secret_values("india", "a", "b", "c")) == {
        "INDIA_YOUTUBE_CLIENT_ID", "INDIA_YOUTUBE_CLIENT_SECRET", "INDIA_YOUTUBE_REFRESH_TOKEN"}


def test_tiktok_channel_is_found_only_when_there_is_exactly_one(monkeypatch):
    chans = [{"id": "t1", "name": "thestateofthings1", "service": "tiktok"},
             {"id": "f1", "name": "The State of Things", "service": "facebook"}]
    monkeypatch.setattr(post_buffer, "list_channels", lambda token, org=None: chans)
    assert post_buffer.resolve_tiktok_channel("k", "o") == "t1"
    chans.append({"id": "t2", "name": "other", "service": "tiktok"})
    with pytest.raises(RuntimeError):
        post_buffer.resolve_tiktok_channel("k", "o")


def test_buffer_without_tiktok_id_resolves_it(calls, monkeypatch):
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_ID", "1")
    monkeypatch.setenv("MAIN_FACEBOOK_PAGE_TOKEN", "t")
    monkeypatch.setenv("BUFFER_API_KEY", "k")
    monkeypatch.setattr(post_buffer, "resolve_tiktok_channel", lambda token, org=None: "t1")
    assert _run(monkeypatch, "--video-url", "https://m/v.mp4") == 0
    assert calls == [("reel", "https://m/v.mp4", "caption"), ("buffer", "t1")]
