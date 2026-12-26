from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont


def scaled_font(font, scale: float):
    if isinstance(font, ImageFont.FreeTypeFont) and scale != 1:
        return font.font_variant(size=max(1, round(font.size * scale)))
    return font


def render_frame(
    color: Image.Image,
    gray: Image.Image,
    size: int,
    usage: float | None,
    healthy: bool,
    font: ImageFont.FreeTypeFont,
    *,
    missing_text: str = "--",
    scale: float = 1,
) -> Image.Image:
    """Draw at the monitor's pixel density, preserving the deer's pixel artwork."""
    def px(value):
        return round(value * scale)

    font = scaled_font(font, scale)
    frame = Image.new("RGBA", (px(size), px(size)))
    gauge = px(size - 32)
    image_x = px(16)
    image_y = px(4)
    ghost = gray.resize((gauge, gauge), Image.Resampling.NEAREST)
    ghost.putalpha(ghost.getchannel("A").point(lambda alpha: round(alpha * 0.4)))
    frame.alpha_composite(ghost, (image_x, image_y))
    if usage is not None:
        fill_height = round(gauge * usage / 100)
        if fill_height > 0:
            source = color if healthy else gray
            scaled = source.resize((gauge, gauge), Image.Resampling.NEAREST)
            filled = scaled.crop((0, gauge - fill_height, gauge, gauge))
            frame.alpha_composite(filled, (image_x, image_y + gauge - fill_height))

    value_text = f"{usage:.0f}%" if usage is not None else missing_text
    label_width = round(font.getlength(value_text)) + px(10)
    label = Image.new("RGBA", (label_width, px(24)))
    ImageDraw.Draw(label).rounded_rectangle(
        (0, 0, label_width - 1, label.height - 1), radius=px(3), fill=(43, 32, 22, 230)
    )
    frame.alpha_composite(label, ((frame.width - label_width) // 2, px(size - 24)))
    text = Image.new("RGBA", frame.size)
    ImageDraw.Draw(text).text(
        (px(size / 2), px(size - 12)), value_text, font=font, anchor="mm",
        fill="white" if healthy else "lightgray",
    )
    return Image.alpha_composite(frame, text)


def panel_layout(
    mode: str, size: int, panel_width: int, count: int, scale: float = 1,
) -> tuple[int, int, int, int]:
    panel_height = count * (54 if mode == "bars" else 40) + 12
    if mode == "bars":
        logical = (panel_width, panel_height, 0, 0)
    else:
        height = max(size, panel_height)
        logical = (size + 8 + panel_width, height, size + 8, (height - panel_height) // 2)
    return tuple(round(value * scale) for value in logical)


def bubble_row_top(panel_y: int, index: int, scale: float) -> int:
    """Return a row boundary in physical pixels, including layout rounding."""
    return panel_y + round((6 + index * 40) * scale)


def render_panel_frame(
    color, gray, size, usage, healthy, font, value_font,
    mode, panel_width, rows, primary, *, scale: float = 1,
) -> Image.Image:
    def px(value):
        return round(value * scale)

    width, height, panel_x, panel_y = panel_layout(mode, size, panel_width, len(rows), scale)
    frame = Image.new("RGBA", (width, height))
    row_height = 54 if mode == "bars" else 40
    panel_height = px(row_height * len(rows) + 12)
    draw = ImageDraw.Draw(frame)
    background = (0, 0, 0, 115)
    if mode == "bubble":
        deer = render_frame(color, gray, size, usage, healthy, value_font, scale=scale)
        frame.alpha_composite(deer.crop((0, 0, px(size), px(size - 24))),
                              (0, (height - px(size)) // 2))
        middle = panel_y + panel_height // 2
        draw.polygon([(panel_x, middle - px(6)), (panel_x - px(7), middle),
                      (panel_x, middle + px(6))], fill=background)
    draw.rounded_rectangle(
        (panel_x, panel_y, width - 1, panel_y + panel_height - 1),
        radius=px(14), fill=background, outline=(73, 91, 82, 220), width=max(1, px(1)),
    )
    # Fit in logical units first so narrow panels behave the same at every DPI.
    text_width = panel_width - (43 if mode == "bubble" else 36)
    if isinstance(font, ImageFont.FreeTypeFont):
        while font.size > 10 and any(
            font.getlength(title) + font.getlength("100%") > text_width
            for _, title, _, _ in rows
        ):
            font = font.font_variant(size=font.size - 1)
    font = scaled_font(font, scale)
    overlay = Image.new("RGBA", frame.size)
    overlay_draw = ImageDraw.Draw(overlay)
    text_layer = Image.new("RGBA", frame.size)
    text_draw = ImageDraw.Draw(text_layer)
    colors = {"codex": (229, 231, 235, 77), "gemini": (66, 133, 244, 77),
              "claude": (217, 119, 87, 77)}
    for index, (provider, title, used, available) in enumerate(rows):
        top = (bubble_row_top(panel_y, index, scale) if mode == "bubble"
               else panel_y + px(6 + index * row_height))
        left, right = panel_x + px(15), width - px(15)
        if mode == "bubble":
            if provider == primary:
                overlay_draw.rounded_rectangle((panel_x + px(6), top, width - px(7), top + px(37)),
                                       radius=px(9), fill=(255, 255, 255, 28))
                overlay_draw.ellipse((left - px(4), top + px(17), left - px(1), top + px(20)),
                             fill="#bad5a1")
            text_draw.text((left + px(7), top + px(19)), title, font=font,
                           fill="white", anchor="lm")
            text_draw.text((right, top + px(19)), "—" if used is None else f"{used:.0f}%",
                           font=font, fill="white", anchor="rm")
        else:
            text_draw.text((left, top + px(13)), title, font=font, fill="white", anchor="lm")
            text_draw.text((right, top + px(13)), "—" if used is None else f"{used:.0f}%",
                           font=font, fill="white", anchor="rm")
            if used is not None and used > 0:
                end = left + max(1, round((right - left) * used / 100))
                overlay_draw.rounded_rectangle((left, top + px(30), end, top + px(34)), radius=px(2),
                                       fill=colors[provider] if available else (144, 154, 149, 77))
            if index < len(rows) - 1:
                overlay_draw.line((panel_x + px(10), top + px(row_height) - 1,
                           width - px(11), top + px(row_height) - 1),
                          fill=(102, 126, 117, 90), width=max(1, px(1)))
    frame = Image.alpha_composite(frame, overlay)
    return Image.alpha_composite(frame, text_layer)
