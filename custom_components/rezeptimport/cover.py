"""Restore a photographed recipe illustration without generating new content."""

import io
import math

from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps, ImageStat

FULL_FRAME = ((0, 0), (1, 0), (1, 1), (0, 1))
MAX_PIXELS = 32_000_000


def load_photo(data):
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("Das Foto ist zu groß. Bitte auf höchstens 32 Megapixel verkleinern.")
        return ImageOps.exif_transpose(image).convert("RGB")


def preview_source(data):
    """Provide an upright, metadata-free image for selecting the four corners."""
    image = load_photo(data)
    image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, "JPEG", quality=91)
    return output.getvalue()


def rectify(image, corners):
    if not isinstance(corners, (list, tuple)) or len(corners) != 4 or any(
        not isinstance(point, (list, tuple)) or len(point) != 2 or any(
            type(n) not in (int, float) or not 0 <= n <= 1 for n in point
        ) for point in corners
    ):
        raise ValueError("Wähle die vier Ecken des Gerichtsfotos.")

    points = [(x * (image.width - 1), y * (image.height - 1)) for x, y in corners]
    for index in range(4):
        a, b, c = points[index], points[(index + 1) % 4], points[(index + 2) % 4]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if cross <= 0:
            raise ValueError("Setze die Ecken im Uhrzeigersinn ab der linken oberen Ecke.")

    top_left, top_right, bottom_right, bottom_left = points
    width = max(math.dist(top_left, top_right), math.dist(bottom_left, bottom_right))
    height = max(math.dist(top_left, bottom_left), math.dist(top_right, bottom_right))
    if min(width, height) < 48:
        raise ValueError("Der Bildausschnitt ist zu klein. Wähle eine größere Fläche.")
    scale = min(1, 1600 / max(width, height))
    out_width, out_height = round(width * scale), round(height * scale)

    # Map the output rectangle onto the source quadrilateral with a projective transform.
    x0, y0 = top_left
    x1, y1 = top_right
    x2, y2 = bottom_right
    x3, y3 = bottom_left
    dx1, dx2, sx = x1 - x2, x3 - x2, x0 - x1 + x2 - x3
    dy1, dy2, sy = y1 - y2, y3 - y2, y0 - y1 + y2 - y3
    determinant = dx1 * dy2 - dx2 * dy1
    perspective_x = (sx * dy2 - dx2 * sy) / determinant
    perspective_y = (dx1 * sy - sx * dy1) / determinant
    coefficients = (
        (x1 - x0 + perspective_x * x1) / out_width,
        (x3 - x0 + perspective_y * x3) / out_height,
        x0,
        (y1 - y0 + perspective_x * y1) / out_width,
        (y3 - y0 + perspective_y * y3) / out_height,
        y0,
        perspective_x / out_width,
        perspective_y / out_height,
    )
    return image.transform(
        (out_width, out_height), Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BICUBIC,
    )


def restore_photo(data, corners, rotation=0):
    if type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise ValueError("Ungültige Bilddrehung.")
    image = rectify(load_photo(data), corners).rotate(-rotation, expand=True)

    # A gentle color balance reduces casts without neutralizing naturally colored dishes.
    means = ImageStat.Stat(image).mean
    neutral = sum(means) / 3
    gains = [max(.91, min(1.09, (neutral / max(channel_mean, 1)) ** .28)) for channel_mean in means]
    image = Image.merge("RGB", [
        channel.point(lambda value: value * gain)
        for channel, gain in zip(image.split(), gains)
    ])
    luminance = image.convert("L")
    illumination = luminance.filter(ImageFilter.GaussianBlur(radius=max(12, min(image.size) / 18)))
    average = ImageStat.Stat(illumination).mean[0]
    # Lift broad shadows and tame glare gently, retaining detail and food texture.
    brighter = illumination.point(lambda v: min(57, max(0, (average - v) * .75)))
    darker = ImageChops.multiply(
        illumination.point(lambda v: min(82, max(0, (v - average - 9) * 1.1))),
        luminance.point(lambda v: min(255, max(0, (v - 130) * 2.5))),
    )
    image = Image.composite(ImageEnhance.Brightness(image).enhance(1.37), image, brighter)
    image = Image.composite(ImageEnhance.Brightness(image).enhance(.76), image, darker)
    image = Image.blend(image, ImageOps.autocontrast(image, cutoff=1, preserve_tone=True), .20)
    image = ImageEnhance.Color(image).enhance(1.04)
    image = image.filter(ImageFilter.UnsharpMask(radius=1, percent=38, threshold=4))

    grayscale = image.convert("L")
    interior = grayscale.crop((2, 2, image.width - 2, image.height - 2))
    edge_signal = ImageStat.Stat(interior.filter(ImageFilter.FIND_EDGES).crop(
        (1, 1, interior.width - 1, interior.height - 1),
    )).stddev[0]
    warning = ""
    if min(image.size) < 350 or edge_signal < 5:
        warning = "Das Foto ist klein oder unscharf. Prüfe, ob ein anderes Titelbild besser geeignet ist."
    elif sum(grayscale.histogram()[248:]) > image.width * image.height * .09:
        warning = "Helle Reflexe können sichtbar bleiben. Prüfe das Ergebnis in der Vorschau."

    output = io.BytesIO()
    image.save(output, "JPEG", quality=91, optimize=True)
    return output.getvalue(), warning
