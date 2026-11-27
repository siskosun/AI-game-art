import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageChops, ImageDraw

from gameart.imaging import build_atlas, contact_sheet, inspect_image, normalize_image, sha256_file, slice_sheet


class ImagingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def sprite(self, name="sprite", size=(32, 32), fill=(112, 160, 80, 255)):
        image = Image.new("RGBA", size)
        ImageDraw.Draw(image).rectangle((4, 4, size[0] - 5, size[1] - 5), fill=fill)
        path = self.root / f"{name}.png"
        image.save(path)
        return path

    def spec(self, **changes):
        return {"width": 32, "height": 32, "transparent": True, "pixel_art": True, **changes}

    def test_empty_and_opaque_are_rejected(self):
        blank = self.root / "blank.png"
        Image.new("RGBA", (32, 32)).save(blank)
        self.assertFalse(inspect_image(blank, self.spec())["passed"])
        Image.new("RGB", (32, 32), "red").save(self.root / "opaque.png")
        self.assertFalse(inspect_image(self.root / "opaque.png", self.spec())["passed"])
        self.assertTrue(inspect_image(self.root / "opaque.png", self.spec(transparent=False))["passed"])

    def test_size_partial_alpha_and_budget_are_real_gates(self):
        sprite = self.sprite()
        self.assertTrue(inspect_image(sprite, self.spec(max_colors=None, min_occupancy=None))["passed"])
        self.assertFalse(inspect_image(sprite, self.spec(width=64))["passed"])
        self.assertFalse(inspect_image(sprite, self.spec(min_occupancy=.9))["passed"])
        soft = self.sprite("soft", fill=(12, 34, 56, 128))
        self.assertFalse(inspect_image(soft, self.spec())["passed"])
        self.assertTrue(inspect_image(soft, self.spec(pixel_art=False))["passed"])
        self.assertTrue(inspect_image(sprite, self.spec(max_colors=1))["passed"])
        self.assertFalse(inspect_image(sprite, self.spec(palette_policy="exact"), ["#ffffff"])["passed"])
        self.assertTrue(inspect_image(sprite, self.spec(), ["#ffffff"])["passed"])

    def test_normalization_preserves_aspect_and_original_bytes(self):
        source = self.sprite(size=(64, 32))
        digest = sha256_file(source)
        destination = self.root / "normalized.png"
        metadata = normalize_image(source, destination, self.spec())
        self.assertEqual(metadata["fitted_size"], [32, 16])
        self.assertEqual(metadata["offset"], [0, 8])
        self.assertEqual(metadata["resampler"], "nearest")
        self.assertEqual(sha256_file(source), digest)
        self.assertTrue(inspect_image(destination, self.spec())["passed"])
        with self.assertRaises((ValueError, FileExistsError)):
            normalize_image(source, source, self.spec())
        with self.assertRaises(FileExistsError):
            normalize_image(source, destination, self.spec())

    def test_normalization_composites_explicit_opaque_background(self):
        output = self.root / "opaque.png"
        normalize_image(self.sprite(), output, self.spec(transparent=False, background="#102030"))
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((0, 0)), (16, 32, 48, 255))
        self.assertTrue(inspect_image(output, self.spec(transparent=False))["passed"])

    def test_atlas_is_deterministic_and_extrudes_edge_pixels(self):
        source = self.root / "edge.png"
        Image.new("RGBA", (16, 24), (20, 40, 60, 128)).save(source)
        other = self.sprite("other", (24, 16))
        entries = [{"id": "edge", "path": source, "spec": {"pivot": [0, 1]}}, {"id": "other", "path": other}]
        first = build_atlas(entries, self.root / "atlas-one", padding=3)
        second = build_atlas(list(reversed(entries)), self.root / "atlas-two", padding=3)
        self.assertEqual(first, second)
        self.assertEqual(sha256_file(self.root / "atlas-one/atlas.png"), sha256_file(self.root / "atlas-two/atlas.png"))
        frame = first["frames"]["edge"]["frame"]
        with Image.open(self.root / "atlas-one/atlas.png") as image:
            self.assertEqual(image.getpixel((frame["x"] - 3, frame["y"] - 3)), (20, 40, 60, 128))
            self.assertEqual(image.getpixel((frame["x"] + frame["w"] + 2, frame["y"] + 3)), (20, 40, 60, 128))
        self.assertEqual(first["frames"]["edge"]["pivot"], {"x": 0, "y": 1})
        with self.assertRaises(ValueError):
            build_atlas(entries + entries[:1], self.root / "duplicate")
        with self.assertRaises(ValueError):
            build_atlas([{"id": "../escape", "path": source}], self.root / "escape")

    def test_nonfitting_atlas_does_not_write_partial_directory(self):
        source = self.sprite(size=(256, 256))
        destination = self.root / "too-small"
        with self.assertRaises(ValueError):
            build_atlas([{"id": "large", "path": source}], destination, max_size=256)
        self.assertFalse(destination.exists())

    def test_slicing_preserves_frame_order_and_rejects_fractional_grid(self):
        source = self.root / "frames.png"
        image = Image.new("RGBA", (32, 16), "red")
        image.paste(Image.new("RGBA", (16, 16), "blue"), (16, 0))
        image.save(source)
        frames = slice_sheet(source, self.root / "sliced", 2, 1)
        with Image.open(frames[0]) as first, Image.open(frames[1]) as second:
            self.assertEqual(first.getpixel((0, 0)), (255, 0, 0, 255))
            self.assertEqual(second.getpixel((0, 0)), (0, 0, 255, 255))
        with self.assertRaises(ValueError):
            slice_sheet(source, self.root / "bad-grid", 3, 1)
        self.assertFalse((self.root / "bad-grid").exists())

    def test_contact_sheet_and_invalid_raster(self):
        output = contact_sheet([{"id": "prop", "name": "林间药剂", "path": self.sprite()}], self.root / "sheet.png")
        with Image.open(output) as image:
            self.assertGreater(image.width, 32)
        invalid = self.root / "not-image.png"
        invalid.write_text("not an image")
        self.assertFalse(inspect_image(invalid, self.spec())["passed"])


if __name__ == "__main__":
    unittest.main()
