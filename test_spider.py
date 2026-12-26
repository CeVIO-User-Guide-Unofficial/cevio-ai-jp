import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import requests
from PIL import Image

from cevio_spider import Mirror, ROOT, paths, resolve


class SpiderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        stream = BytesIO()
        Image.new("RGB", (2, 2)).save(stream, "PNG")
        self.img = ROOT + "image/a b.png"
        self.sub = ROOT + "home/archive/"
        self.data = {
            ROOT: b'<div class="window"><a href="home/archive">more</a></div>',
            self.sub: b'<div class="window"><a href="../../">back</a><img src="../../image/a b.png"></div>',
            self.img: stream.getvalue(),
        }
        def fake(url, headers):
            response = requests.Response()
            response.url = url
            response.status_code = 200
            response._content = self.data[url]
            return response
        mock = patch("cevio_spider.fetch", side_effect=fake)
        self.fetch = mock.start()
        self.addCleanup(mock.stop)

    def test_recursive_and_cached(self):
        mirror = Mirror(self.base)
        mirror.run()
        self.assertEqual(set(mirror.records), set(self.data))
        self.assertEqual(self.fetch.call_count, 3)
        self.assertIn("../images/", (self.base / paths(self.sub)[1]).read_text())
        self.fetch.reset_mock()
        again = Mirror(self.base)
        again.run()
        self.assertEqual(again.stats["written"], 0)
        self.assertEqual(self.fetch.call_count, 2)
        self.fetch.reset_mock()
        Mirror(self.base, offline=True).run()
        self.fetch.assert_not_called()

    def test_collision_and_bad_href(self):
        self.assertNotEqual(paths(self.sub), paths(ROOT + "home/archive2/"))
        self.assertEqual(resolve(self.sub, "home/tsudumi")[0], ROOT + "home/tsudumi/")
        self.assertEqual(resolve(ROOT, "songtrack?a=b#x"), (ROOT + "songtrack/?a=b", "x"))

    def test_corrupt_image_does_not_replace_snapshot(self):
        Mirror(self.base).run()
        old = (self.base / "manifest.json").read_bytes()
        self.data[self.img] = b"not an image"
        self.data[ROOT] = self.data[ROOT].replace(b"more", b"changed")
        with self.assertRaises(SystemExit):
            Mirror(self.base, refresh_images=True).run()
        self.assertEqual(old, (self.base / "manifest.json").read_bytes())
        self.assertIn(b"more", (self.base / paths(ROOT)[1]).read_bytes())

    def test_repair_damaged_cache(self):
        Mirror(self.base).run()
        path = self.base / paths(self.img)[0]
        path.write_bytes(b"broken")
        Mirror(self.base).run()
        self.assertEqual(path.read_bytes(), self.data[self.img])
