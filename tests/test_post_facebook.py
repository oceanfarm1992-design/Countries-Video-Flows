import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import post_facebook as fb  # noqa: E402


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch):
    monkeypatch.setattr(fb, "fetch_bytes", lambda url: b"BYTES:" + url.encode())


class Resp:
    def __init__(self, data, code=200):
        self.data, self.status_code, self.text = data, code, str(data)

    def json(self):
        return self.data


class FakeGraph:
    """Records calls; answers like the Graph API Reels flow."""

    def __init__(self, statuses=("in_progress", "complete")):
        self.calls, self.statuses = [], list(statuses)

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append(("GET", url, params or {}, headers or {}))
        if url.endswith("/123") and (params or {}).get("fields") == "access_token":
            return Resp({"access_token": "PAGE_TOKEN", "id": "123"})
        if url.endswith("/123"):
            return Resp({"id": "123", "name": "Incredible India Facts"})
        return Resp({"status": {"uploading_phase": {"status": self.statuses.pop(0)}}})

    def post(self, url, params=None, timeout=None, headers=None, data=None, files=None):
        self.calls.append(("POST", url, params or {}, headers or {}, data, files))
        if params and params.get("upload_phase") == "start":
            return Resp({"video_id": "v1", "upload_url": "https://rupload.facebook.com/x"})
        return Resp({"success": True})


def test_reel_is_started_uploaded_as_bytes_and_published():
    g = FakeGraph()
    page = fb.Page("123", "TOKEN", session=g)
    assert page.post_reel("https://media/x/final.mp4", "caption", sleep=lambda s: None) == "v1"
    pull = next(c for c in g.calls if "rupload" in c[1])
    assert pull[4] == b"BYTES:https://media/x/final.mp4"
    assert pull[3]["offset"] == "0" and pull[3]["file_size"] == str(len(pull[4])) and "file_url" not in pull[3]
    finish = [c for c in g.calls if c[2].get("upload_phase") == "finish"][0]
    assert finish[2]["video_state"] == "PUBLISHED" and finish[2]["description"] == "caption"


def test_check_names_the_page():
    assert fb.Page("123", "T", session=FakeGraph()).name() == "Incredible India Facts"


def test_graph_errors_are_raised_without_the_token():
    with pytest.raises(fb.FacebookError) as e:
        fb._check(Resp({"error": {"message": "Invalid OAuth access token", "code": 190}}, 400))
    assert "190" in str(e.value) and "TOKEN" not in str(e.value)


def test_a_failed_fetch_stops_before_publishing():
    g = FakeGraph(statuses=("error",))
    with pytest.raises(fb.FacebookError):
        fb.Page("123", "T", session=g).post_reel("u", "c", sleep=lambda s: None)
    assert not any(c[2].get("upload_phase") == "finish" for c in g.calls)


def test_without_secrets_it_skips(monkeypatch):
    monkeypatch.delenv("FACEBOOK_PAGE_ID", raising=False)
    monkeypatch.delenv("FACEBOOK_PAGE_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["post_facebook.py", "--check"])
    assert fb.main() == 0


def test_a_system_user_token_is_swapped_for_the_pages_own_token():
    g = FakeGraph()
    page = fb.Page("123", "SYSTEM_TOKEN", session=g)
    assert page.use_page_token() and page.token == "PAGE_TOKEN"
    page.post_reel("u", "c", sleep=lambda s: None)
    finish = [c for c in g.calls if c[2].get("upload_phase") == "finish"][0]
    assert finish[2]["access_token"] == "PAGE_TOKEN"


class ChunkGraph(FakeGraph):
    """Answers like the regular-video resumable upload, asking for 10-byte chunks."""

    def post(self, url, params=None, timeout=None, headers=None, data=None, files=None):
        self.calls.append(("POST", url, params or {}, headers or {}, data, files))
        phase = (params or {}).get("upload_phase")
        if phase == "start":
            size = int(params["file_size"])
            return Resp({"upload_session_id": "s1", "video_id": "v9", "start_offset": "0", "end_offset": str(min(10, size))})
        if phase == "transfer":
            start = int(params["start_offset"]) + len(files["video_file_chunk"][1])
            return Resp({"start_offset": str(start), "end_offset": str(min(start + 10, self.size))})
        return Resp({"success": True})


def test_long_videos_go_up_in_chunks_as_regular_page_videos():
    g = ChunkGraph()
    g.size = len(b"BYTES:https://media/x/final.mp4")
    page = fb.Page("123", "T", session=g)
    assert fb.post_video(page, "https://media/x/final.mp4", "India in 12 Charts", "desc") == "v9"
    calls = [c for c in g.calls if c[1].endswith("/123/videos")]
    assert all(c[1].startswith("https://graph-video.facebook.com/") for c in calls)
    chunks = b"".join(c[5]["video_file_chunk"][1] for c in calls if c[2].get("upload_phase") == "transfer")
    assert chunks == b"BYTES:https://media/x/final.mp4"          # every byte, in order, once
    finish = calls[-1][2]
    assert finish["upload_phase"] == "finish" and finish["upload_session_id"] == "s1"
    assert finish["title"] == "India in 12 Charts" and finish["description"] == "desc"


def test_a_chunk_error_stops_before_publishing():
    class Broken(ChunkGraph):
        def post(self, url, params=None, **kw):
            if (params or {}).get("upload_phase") == "transfer":
                return Resp({"error": {"message": "chunk failed", "code": 6000}}, 400)
            return super().post(url, params=params, **kw)
    g = Broken()
    g.size = 40
    with pytest.raises(fb.FacebookError):
        fb.post_video(fb.Page("123", "T", session=g), "u", "t", "d")
    assert not any(c[2].get("upload_phase") == "finish" for c in g.calls)


def test_chart_photo_is_uploaded_as_a_file():
    g = FakeGraph()
    fb.post_photo(fb.Page("123", "T", session=g), "https://media/c/chart.jpg", "cap")
    call = [c for c in g.calls if c[1].endswith("/123/photos")][0]
    assert call[5]["source"][1] == b"BYTES:https://media/c/chart.jpg" and "url" not in call[2]
