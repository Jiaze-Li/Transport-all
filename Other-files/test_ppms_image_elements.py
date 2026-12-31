"""The rounded cards and buttons are ttk image elements.  ttk fills a large
widget by repeating the plain middle of the image, so that middle must be
large: with a 1 px middle every card was drawn one pixel at a time, and on
Windows one window change took minutes (2026-12-12)."""

from __future__ import annotations

import unittest

from transport.ppms.ui.theme import IMAGE_CENTER_PX, rounded_rectangle_rows, widen_center


class WidenCenterTests(unittest.TestCase):
    def test_the_middle_is_large_and_the_edges_are_kept(self):
        pixels = [row[1:-1].split(" ") for row in rounded_rectangle_rows(9, "#ffffff", "#e3e5e8", "#f4f5f7")]
        edge = 10
        wide = widen_center(pixels, (edge, edge, edge, edge))
        self.assertEqual(len(wide[0]) - 2 * edge, IMAGE_CENTER_PX)
        self.assertEqual(len(wide) - 2 * edge, IMAGE_CENTER_PX)
        self.assertEqual(wide[0][:edge], pixels[0][:edge])
        self.assertEqual(wide[-1][-edge:], pixels[-1][-edge:])
        middle = {color for row in wide[edge:-edge] for color in row[edge:-edge]}
        self.assertEqual(middle, {"#ffffff"})

    def test_a_strip_keeps_its_rows(self):
        wide = widen_center([["#fff"] * 3, ["#fff"] * 3, ["#ddd"] * 3], (1, 1, 1, 1))
        self.assertEqual(wide[-1], ["#ddd"] * len(wide[-1]))
        self.assertEqual(len(wide), 2 + IMAGE_CENTER_PX)


if __name__ == "__main__":
    unittest.main()
