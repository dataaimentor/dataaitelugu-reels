"""Offline tests for agents/confirmed_publish.py (Drive + Meta mocked)."""
import importlib.util
import io
import json
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from datetime import date
from pathlib import Path

# Use the real agents.meta_publish when present (CI / repo checkout) so the
# error class matches what confirmed_publish imports at runtime; stub it only
# when running this file outside the repo. Never overwrite a real module:
# that would poison later test modules in the same unittest process.
try:
    from agents.meta_publish import MetaPublishError
except ImportError:
    _agents = types.ModuleType("agents")
    _agents.__path__ = []
    _meta = types.ModuleType("agents.meta_publish")

    class MetaPublishError(RuntimeError):
        pass

    _meta.MetaPublishError = MetaPublishError
    _meta.MetaPublisher = object
    sys.modules.setdefault("agents", _agents)
    sys.modules.setdefault("agents.meta_publish", _meta)

_spec = importlib.util.spec_from_file_location(
    "confirmed_publish",
    Path(__file__).resolve().parent.parent / "agents" / "confirmed_publish.py")
cp = importlib.util.module_from_spec(_spec)
sys.modules["confirmed_publish"] = cp
_spec.loader.exec_module(cp)

DETAILS_WEEK1 = """DATA AI TELUGU - PUBLISH DETAILS

RULES (from Sai):
- Publish ONLY files in this Confirmed week folder.

=== EP01 - 2027-01-01 8:00 AM IST ===
File: carousel-epic01-sarathi.zip (slides in order) / carousel-epic01-sarathi.pdf
Post type: Carousel
Account: @dataaitelugu only
Caption:
Krishna did not fight. He held the control.
SAVE chesukondi. #DataAITelugu

=== EP02 - 2027-01-02 8:00 AM IST ===
File: carousel-epic02-sanjaya.zip (slides in order) / carousel-epic02-sanjaya.pdf
Post type: Carousel
Account: @dataaitelugu only
Caption:
ChatGPT is not Sanjaya.
Comment cheppandi. #DataAITelugu

POSTING NOTE (music):
Search: "Mahabharat theme", volume low.

=== WEEKLY RECAP - 2027-01-03 8:00 AM IST ===
File: sunday-recap-jan3.png
Post type: Single image, tag/mention post
Accounts: post on @dataaitelugu, tag/mention @dataaimentor and @dataainews
Caption:
Ee week recap. Follow @dataaitelugu @dataaimentor @dataainews
#WeeklyRecap
"""

DETAILS_WEEK2 = """=== EP03 - 2027-01-04 8:00 AM IST ===
File: carousel-epic03-golden-deer.zip / carousel-epic03-golden-deer.pdf
Post type: Carousel
Caption:
Golden deer caption.
"""


def png(w=1080, h=1350):
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def make_zip(n=3, w=1080, h=1350):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(1, n + 1):
            zf.writestr(f"slide-{i:02d}.png", png(w, h))
        zf.writestr("CAPTION.md", "ignored")
    return buf.getvalue()


class FakeDrive(cp.DriveClient):
    def __init__(self, weeks):
        # weeks: {folder_name: {file_name: bytes}}
        self.weeks = weeks
        self.folder_id = "confirmed-root"

    def list_children(self, folder_id):
        if folder_id == "confirmed-root":
            return [{"id": f"week:{name}", "name": name, "mimeType": cp.FOLDER_MIME}
                    for name in self.weeks]
        name = folder_id.split("week:", 1)[1]
        return [{"id": f"file:{name}/{fn}", "name": fn, "mimeType": "application/octet-stream"}
                for fn in self.weeks[name]]

    def download(self, file_id):
        week, fn = file_id.split("file:", 1)[1].split("/", 1)
        return self.weeks[week][fn]


def fake_drive():
    return FakeDrive({
        "Week 1 (Jan 1-3)": {
            "PUBLISH_DETAILS.txt": DETAILS_WEEK1.encode(),
            "carousel-epic01-sarathi.zip": make_zip(),
            "carousel-epic02-sanjaya.zip": make_zip(12),
            "sunday-recap-jan3.png": png(),
        },
        "Week 2 (Jan 4-10)": {
            "PUBLISH_DETAILS.txt": DETAILS_WEEK2.encode(),
            "carousel-epic03-golden-deer.zip": make_zip(),
        },
    })


class FakeMeta:
    def __init__(self, live=None):
        self.live = live
        self.carousel_calls = []
        self.image_calls = []

    def find_live(self, caption):
        return self.live

    def publish_carousel(self, urls, caption):
        self.carousel_calls.append((urls, caption))
        return {"media_id": "m1", "permalink": "https://www.instagram.com/p/TEST1/"}

    def publish_image(self, url, caption):
        self.image_calls.append((url, caption))
        return {"media_id": "m2", "permalink": "https://www.instagram.com/p/TEST2/"}


class FakeHost:
    def __init__(self):
        self.calls = []

    def host_slides(self, item, slides):
        self.calls.append((item.file_name, len(slides)))
        return [f"https://raw.example/{item.publish_date}/slide-{i:02d}.png"
                for i in range(1, len(slides) + 1)]


class ParserTests(unittest.TestCase):
    def test_episode_recap_and_posting_note_excluded(self):
        items = cp.parse_publish_details(DETAILS_WEEK1, "Week 1 (Jan 1-3)")
        self.assertEqual([i.title for i in items], ["EP01", "EP02", "WEEKLY RECAP"])
        ep02 = items[1]
        self.assertEqual(ep02.file_name, "carousel-epic02-sanjaya.zip")
        self.assertEqual(ep02.publish_date, date(2027, 1, 2))
        self.assertIn("ChatGPT is not Sanjaya.", ep02.caption)
        self.assertNotIn("POSTING NOTE", ep02.caption)
        self.assertNotIn("Mahabharat theme", ep02.caption)
        recap = items[2]
        self.assertTrue(recap.is_recap)
        self.assertEqual(recap.file_name, "sunday-recap-jan3.png")

    def test_select_across_week_folders(self):
        drive = fake_drive()
        self.assertEqual(drive.find_item(date(2027, 1, 4)).file_name,
                         "carousel-epic03-golden-deer.zip")
        self.assertEqual(drive.find_item(date(2027, 1, 3)).title, "WEEKLY RECAP")
        self.assertIsNone(drive.find_item(date(2027, 2, 1)))

    def test_duplicate_date_rejected(self):
        items = cp.parse_publish_details(DETAILS_WEEK1) * 2
        with self.assertRaises(cp.ConfirmedError):
            cp.select_item(items, date(2027, 1, 2))


class SlideTests(unittest.TestCase):
    def test_extract_order_and_dimensions(self):
        slides = cp.extract_slides(make_zip(12), "x.zip")
        self.assertEqual(len(slides), 12)
        self.assertEqual((slides[0].width, slides[0].height), (1080, 1350))

    def test_mixed_dimensions_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("slide-01.png", png(1080, 1350))
            zf.writestr("slide-02.png", png(1080, 1080))
        with self.assertRaises(cp.ConfirmedError):
            cp.extract_slides(buf.getvalue(), "x.zip")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_publish_carousel_and_state_then_dedupe(self):
        meta, host = FakeMeta(), FakeHost()
        r = cp.run("publish", date(2027, 1, 2), drive=fake_drive(), meta=meta,
                   host=host, state_path=self.state)
        self.assertEqual(r.status, "published")
        self.assertEqual(len(meta.carousel_calls[0][0]), 12)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["2027-01-02:carousel-epic02-sanjaya.zip"]["permalink"],
                         "https://www.instagram.com/p/TEST1/")
        # Retry next hour: state dedupe, no second publish.
        meta2 = FakeMeta()
        r2 = cp.run("retry", date(2027, 1, 2), drive=fake_drive(), meta=meta2,
                    host=FakeHost(), state_path=self.state)
        self.assertEqual(r2.status, "already_live")
        self.assertEqual(meta2.carousel_calls, [])

    def test_seeded_ep01_never_republishes(self):
        cp.save_state({"2027-01-01:carousel-epic01-sarathi.zip": {
            "status": "published", "permalink": "https://www.instagram.com/p/Dho4ErDCVaP/"}},
            self.state)
        meta = FakeMeta()
        r = cp.run("retry", date(2027, 1, 1), drive=fake_drive(), meta=meta,
                   host=FakeHost(), state_path=self.state)
        self.assertEqual(r.status, "already_live")
        self.assertEqual(meta.carousel_calls, [])

    def test_already_live_caption_check_records_state(self):
        meta = FakeMeta(live={"id": "9", "permalink": "https://www.instagram.com/p/LIVE/",
                              "caption": "ChatGPT is not Sanjaya."})
        r = cp.run("publish", date(2027, 1, 2), drive=fake_drive(), meta=meta,
                   host=FakeHost(), state_path=self.state)
        self.assertEqual(r.status, "already_live")
        self.assertEqual(meta.carousel_calls, [])
        self.assertIn("2027-01-02:carousel-epic02-sanjaya.zip",
                      json.loads(self.state.read_text()))

    def test_recap_single_image(self):
        meta = FakeMeta()
        r = cp.run("publish", date(2027, 1, 3), drive=fake_drive(), meta=meta,
                   host=FakeHost(), state_path=self.state)
        self.assertEqual(r.status, "published")
        self.assertEqual(len(meta.image_calls), 1)
        self.assertIn("@dataaimentor", meta.image_calls[0][1])

    def test_prep_and_dry_run_publish_nothing(self):
        meta, host = FakeMeta(), FakeHost()
        r = cp.run("prep", date(2027, 1, 2), drive=fake_drive(), meta=meta,
                   host=host, state_path=self.state)
        self.assertEqual((r.status, r.slides), ("prepared", 12))
        r = cp.run("publish", date(2027, 1, 2), dry_run=True, drive=fake_drive(),
                   meta=meta, host=host, state_path=self.state)
        self.assertEqual(r.status, "dry_run")
        self.assertEqual((meta.carousel_calls, host.calls), ([], []))
        self.assertFalse(self.state.exists())

    def test_no_item_prep_warns_publish_fails(self):
        r = cp.run("prep", date(2027, 2, 1), drive=fake_drive(), state_path=self.state)
        self.assertEqual(r.status, "no_item")
        with self.assertRaises(cp.ConfirmedError):
            cp.run("publish", date(2027, 2, 1), drive=fake_drive(), state_path=self.state)

    def test_missing_drive_setup_names_exact_secret_and_variable(self):
        import os
        old = {k: os.environ.pop(k, None)
               for k in ("GOOGLE_SERVICE_ACCOUNT_JSON", "DRIVE_CONFIRMED_FOLDER_ID")}
        try:
            with self.assertRaises(cp.ConfirmedError) as ctx:
                cp.DriveClient.from_env()
            self.assertIn("GOOGLE_SERVICE_ACCOUNT_JSON", str(ctx.exception))
            self.assertIn("DRIVE_CONFIRMED_FOLDER_ID", str(ctx.exception))
        finally:
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


class FakePublisher:
    """Stands in for agents.meta_publish.MetaPublisher."""
    ig_user_id = "123"

    def __init__(self, fail_publish=False, reject_tags=False):
        self.fail_publish = fail_publish
        self.reject_tags = reject_tags
        self.containers = []

    def create_container(self, payload):
        self.containers.append(payload)
        if self.reject_tags and "user_tags" in payload:
            raise MetaPublishError("Invalid parameter: user_tags")
        return f"c{len(self.containers)}"

    def wait_for_container(self, cid):
        return "FINISHED"

    def publish_container(self, cid):
        if self.fail_publish:
            raise MetaPublishError("HTTP 403 after publish")
        return "media1"

    def get_publication_details(self, mid):
        return {"permalink": "https://www.instagram.com/p/OK/", "timestamp": "2027-01-02T08:00:00+0530"}

    def _request(self, method, path, params=None, data=None, timeout=30):
        return {"data": [{"id": "media1", "caption": "ChatGPT is not Sanjaya.\nmore",
                          "permalink": "https://www.instagram.com/p/RECOVERED/"}]}


class MetaWrapperTests(unittest.TestCase):
    def test_carousel_children_then_parent(self):
        pub = FakePublisher()
        out = cp.MetaCarouselPublisher(pub).publish_carousel(
            ["https://x/1.png", "https://x/2.png"], "cap")
        self.assertEqual(out["permalink"], "https://www.instagram.com/p/OK/")
        self.assertEqual(pub.containers[0]["is_carousel_item"], "true")
        self.assertEqual(pub.containers[-1]["media_type"], "CAROUSEL")
        self.assertEqual(pub.containers[-1]["children"], "c1,c2")

    def test_publish_then_error_recovers_via_recent_media(self):
        pub = FakePublisher(fail_publish=True)
        out = cp.MetaCarouselPublisher(pub).publish_carousel(
            ["https://x/1.png", "https://x/2.png"], "ChatGPT is not Sanjaya.")
        self.assertTrue(out["recovered"])
        self.assertEqual(out["permalink"], "https://www.instagram.com/p/RECOVERED/")

    def test_recap_user_tags_and_fallback(self):
        pub = FakePublisher()
        cp.MetaCarouselPublisher(pub).publish_image("https://x/r.png", "recap")
        self.assertIn("dataaimentor", pub.containers[0]["user_tags"])
        pub2 = FakePublisher(reject_tags=True)
        out = cp.MetaCarouselPublisher(pub2).publish_image("https://x/r.png", "recap")
        self.assertEqual(out["permalink"], "https://www.instagram.com/p/OK/")
        self.assertNotIn("user_tags", pub2.containers[-1])


if __name__ == "__main__":
    unittest.main()
