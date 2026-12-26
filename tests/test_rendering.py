from pathlib import Path
import unittest

from PIL import Image, ImageDraw, ImageFont, ImageOps

from rendering import render_frame, render_panel_frame, panel_layout


class TransparencyTests(unittest.TestCase):
    def test_ghost_keeps_gray_rgb_and_partial_alpha_until_windows_composites(self):
        font = ImageFont.load_default()
        assets = Path(__file__).resolve().parents[1] / "assets"
        for style in ("round", "antlers"):
            with Image.open(assets / f"deer-{style}.png") as image:
                color = image.convert("RGBA")
            gray = ImageOps.grayscale(color).convert("RGBA")
            gray.putalpha(color.getchannel("A"))
            for size in (128, 160):
                with self.subTest(style=style, size=size):
                    frame = render_frame(color, gray, size, 42, True, font)
                    scale = (size - 32) // 16
                    ghost_samples = 0
                    fill_samples = 0
                    for y in range(16):
                        for x in range(16):
                            if color.getpixel((x, y))[3] != 255:
                                continue
                            point = (16 + x * scale + scale // 2,
                                     4 + y * scale + scale // 2)
                            if y < 8:
                                r, g, b, alpha = frame.getpixel(point)
                                self.assertEqual((r, g, b), gray.getpixel((x, y))[:3])
                                self.assertEqual(alpha, 102)
                                ghost_samples += 1
                            elif y > 10:
                                self.assertEqual(frame.getpixel(point), color.getpixel((x, y)))
                                fill_samples += 1
                    self.assertGreater(ghost_samples, 0)
                    self.assertGreater(fill_samples, 0)
                    self.assertEqual(frame.getpixel((0, 0))[3], 0)

    def test_last_usage_remains_filled_in_gray_after_an_error(self):
        color = Image.new("RGBA", (16, 16), (183, 123, 67, 255))
        gray = ImageOps.grayscale(color).convert("RGBA")
        frame = render_frame(color, gray, 128, 42, False, ImageFont.load_default())
        self.assertEqual(frame.getpixel((20, 90)), gray.getpixel((0, 0)))


class PanelTests(unittest.TestCase):
    def test_translucent_decorations_composite_over_panel_background(self):
        font = ImageFont.load_default(size=14)
        color = Image.new("RGBA", (16, 16), "white")
        rows = [("codex", "Codex", 43, True), ("gemini", "Gemini", 8, True)]
        for mode in ("bubble", "bars"):
            for scale in (1, 1.25, 1.5, 2):
                with self.subTest(mode=mode, scale=scale):
                    frame = render_panel_frame(
                        color, color, 128, 43, True, font, font,
                        mode, 148, rows, "codex", scale=scale,
                    )
                    _, _, x, y = panel_layout(mode, 128, 148, 2, scale)
                    samples = ([(74, 10, (255, 255, 255, 28))] if mode == "bubble"
                               else [(20, 38, (229, 231, 235, 77)),
                                     (74, None, (102, 126, 117, 90))])
                    for dx, dy, foreground in samples:
                        point = (x + round(dx * scale),
                                 y + (round(dy * scale) if dy is not None
                                      else round(6 * scale) + round(54 * scale) - 1))
                        expected = Image.alpha_composite(
                            Image.new("RGBA", (1, 1), (0, 0, 0, 115)),
                            Image.new("RGBA", (1, 1), foreground),
                        ).getpixel((0, 0))
                        self.assertEqual(frame.getpixel(point), expected)
                        self.assertNotEqual(frame.getpixel(point), foreground)
                        if mode == "bubble":
                            self.assertEqual(expected, (55, 55, 55, 130))

    def test_native_dpi_renders_more_pixels_without_upscaling_finished_text(self):
        font = ImageFont.load_default(size=14)
        color = Image.new("RGBA", (16, 16), (183, 123, 67, 255))
        gray = ImageOps.grayscale(color).convert("RGBA")
        rows = [("codex", "Codex", 43, True), ("gemini", "Gemini", 8, True),
                ("claude", "Claude", None, False)]
        classic = render_frame(color, gray, 128, 43, True, font, scale=2)
        self.assertEqual(classic.size, (256, 256))
        for mode in ("bubble", "bars"):
            base = render_panel_frame(
                color, gray, 128, 43, True, font, font, mode, 148, rows, "codex"
            )
            for scale in (1.0, 1.25, 1.5, 2.0):
                with self.subTest(mode=mode, scale=scale):
                    frame = render_panel_frame(
                        color, gray, 128, 43, True, font, font,
                        mode, 148, rows, "codex", scale=scale,
                    )
                    self.assertEqual(
                        frame.size, panel_layout(mode, 128, 148, len(rows), scale)[:2]
                    )
                    self.assertEqual(frame.getpixel((0, 0))[3], 0)
                    if scale == 2:
                        self.assertEqual(frame.size, (base.width * 2, base.height * 2))
                        self.assertNotEqual(
                            frame.tobytes(),
                            base.resize(frame.size, Image.Resampling.NEAREST).tobytes(),
                        )

    def test_text_edges_use_source_over_on_translucent_background(self):
        font = ImageFont.load_default(size=14)
        color = Image.new("RGBA", (16, 16), (183, 123, 67, 255))
        gray = ImageOps.grayscale(color).convert("RGBA")
        for mode in ("bubble", "bars"):
            with self.subTest(mode=mode):
                frame = render_panel_frame(
                    color, gray, 128, 43, True, font, font, mode, 148,
                    [("codex", "Codex", 43, True)], "codex",
                )
                _, _, px, py = panel_layout(mode, 128, 148, 1)
                layer = Image.new("RGBA", frame.size)
                origin = (px + (22 if mode == "bubble" else 15),
                          py + 6 + (19 if mode == "bubble" else 13))
                ImageDraw.Draw(layer).text(origin, "Codex", font=font, fill="white", anchor="lm")
                background = (55, 55, 55, 130) if mode == "bubble" else (0, 0, 0, 115)
                expected = Image.alpha_composite(Image.new("RGBA", frame.size, background), layer)
                edges = 0
                for y in range(frame.height):
                    for x in range(frame.width):
                        if 0 < layer.getpixel((x, y))[3] < 255:
                            self.assertEqual(frame.getpixel((x, y)), expected.getpixel((x, y)))
                            edges += 1
                self.assertGreater(edges, 0)

    def test_layout_and_transparency_for_all_provider_counts(self):
        font = ImageFont.load_default()
        color = Image.new("RGBA", (16, 16), (183, 123, 67, 255))
        gray = ImageOps.grayscale(color).convert("RGBA")
        rows = [("codex", "Codex", 43, True), ("gemini", "Gemini", 8, True),
                ("claude", "Claude", None, False)]
        for mode in ("bubble", "bars"):
            for count in (1, 2, 3):
                for panel_width in (110, 148, 200):
                    with self.subTest(mode=mode, count=count, width=panel_width):
                        frame = render_panel_frame(
                            color, gray, 128, 43, True, font, font,
                            mode, panel_width, rows[:count], "codex",
                        )
                        self.assertEqual(frame.size, panel_layout(mode, 128, panel_width, count)[:2])
                        self.assertEqual(frame.getpixel((0, 0))[3], 0)
                        if mode == "bubble":
                            _, _, px, py = panel_layout(mode, 128, panel_width, count)
                            self.assertLess(frame.getpixel((px + panel_width // 2, py + 3))[3], 235)
                        if mode == "bars":
                            self.assertEqual(frame.width, panel_width)
                            self.assertEqual(
                                frame.getpixel((16, 38)),
                                Image.alpha_composite(
                                    Image.new("RGBA", (1, 1), (0, 0, 0, 115)),
                                    Image.new("RGBA", (1, 1), (229, 231, 235, 77)),
                                ).getpixel((0, 0)),
                            )


if __name__ == "__main__":
    unittest.main()
