import io, unittest
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from agents.story_top_post import score, select, slot_for_now, hook_from_caption, render_story

def m(i, s): return {"id": str(i), "_score": s, "like_count": 0, "comments_count": 0}

class T(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(slot_for_now(datetime(2026,1,1,8,tzinfo=timezone.utc)), "1330")
        self.assertEqual(slot_for_now(datetime(2026,1,1,13,tzinfo=timezone.utc)), "1830")
        self.assertEqual(slot_for_now(datetime(2026,1,1,16,tzinfo=timezone.utc)), "2130")
    def test_score_insights_over_likes(self):
        self.assertGreater(score(m(1,0), {"views": 1000, "saved": 5}),
                           score({"like_count": 10, "comments_count": 1}, {}))
    def test_next_top_no_repeat_day_7d(self):
        media=[m(1,100),m(2,90),m(3,80)]
        hist=[{"media_id":"1","date":"2026-12-26"},{"media_id":"2","date":"2026-12-24"}]
        self.assertEqual(select(media,hist,"2026-12-26","1830")["id"],"3")
    def test_slot2_no_distinct_skips(self):
        hist=[{"media_id":"1","date":"2026-12-26"}]
        self.assertIsNone(select([m(1,10)],hist,"2026-12-26","1830"))
        self.assertIsNone(select([],[],"2026-12-26","2130"))
    def test_first_slot_reuses_oldest(self):
        media=[m(1,100),m(2,90)]
        hist=[{"media_id":"1","date":"2026-12-25"},{"media_id":"2","date":"2026-12-20"}]
        # both within 7d of 26th? 20th is 6d -> reuse oldest used = 2
        self.assertEqual(select(media,hist,"2026-12-26","1330")["id"],"2")
    def test_hook_and_render(self):
        self.assertEqual(hook_from_caption("SQL ante enti? #data\nmore"), "SQL ante enti?  more"[:90].strip() if False else "SQL ante enti?")
        from PIL import Image
        buf=io.BytesIO(); Image.new("RGB",(800,1000),(200,100,50)).save(buf,"JPEG")
        with tempfile.TemporaryDirectory() as d:
            out=render_story(buf.getvalue(),"Data ante enti bro?",Path(d)/"s.jpg")
            im=Image.open(out); self.assertEqual(im.size,(1080,1920)); self.assertEqual(im.format,"JPEG")
if __name__=="__main__": unittest.main()
