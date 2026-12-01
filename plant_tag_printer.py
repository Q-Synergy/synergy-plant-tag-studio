from __future__ import annotations

import argparse
import csv
import ctypes
from collections import Counter
from ctypes import wintypes
from dataclasses import dataclass
from functools import lru_cache
from os.path import expandvars
from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import winreg

from PIL import Image, ImageDraw, ImageFont, ImageTk
from reportlab.graphics.barcode.qr import QrCodeWidget


# The values below reproduce the raw PRN settings that were physically tested on
# the CAB MACH1/300.  Keeping them here avoids the Windows driver's stock and
# margin conversions.
DPI = 300
DOTS_PER_MM = DPI / 25.4
LOGICAL_WIDTH_MM = 110.0
PHYSICAL_WIDTH_MM = 100.0
TAG_WIDTH_MM = 25.0
TAG_HEIGHT_MM = 176.0
PITCH_MM = 179.0
PHYSICAL_X_MM = 2.54
PRINTABLE_START_MM = 86.0
MAX_TAG_ID_LENGTH = 30
QR_VERSION = 2
QR_ERROR_LEVEL = "M"
# Keep each module on an exact printer-dot boundary. A 25 x 25 Version 2
# matrix at 9 dots per module is 19.05 mm square at 300 dpi: approximately
# 20 mm, with approximately 3 mm of clear label on every side.
QR_MODULE_PIXELS = 9
QR_QUIET_ZONE_MODULES = 0
QR_MATRIX_MODULES = 21 + (QR_VERSION - 1) * 4
QR_IMAGE_PIXELS = (QR_MATRIX_MODULES + QR_QUIET_ZONE_MODULES * 2) * QR_MODULE_PIXELS
QR_IMAGE_MM = QR_IMAGE_PIXELS / DOTS_PER_MM
QR_CLEARANCE_MM = (TAG_WIDTH_MM - QR_IMAGE_MM) / 2
QR_TOP_MM = TAG_HEIGHT_MM - QR_IMAGE_MM - QR_CLEARANCE_MM
PRINT_SPEED_IPS = 3
ROW_PRINT_SECONDS = 2.8
# Allow for the slower 2 ips setting when the printer controls speed.
PRINTER_SETTINGS_ROW_SECONDS = 4.0
PREVIEW_WIDTH = 400
PREVIEW_HEIGHT = round(PREVIEW_WIDTH * TAG_HEIGHT_MM / PHYSICAL_WIDTH_MM)
MAX_PREVIEW_ROWS = 40

APP_NAME = "Synergy Plant Tag Studio"
APP_VERSION = "1.4.6"
PREFERENCES_KEY = r"Software\Synergy\Plant Tag Studio"
LAST_IMPORT_FOLDER = "LastImportFolder"
SAVE_DESTINATION = "Save as PRN print file…"
PRINT_COMPATIBILITY_NOTICE = (
    "This app sends raw EZPL instructions and is designed only for the CAB "
    "MACH1/300 with 25 mm x 180 mm Dura Tag self-tie plant tags. The app "
    "cannot verify the physical printer or loaded stock; another setup may "
    "produce incorrect output or unexpected printer behavior."
)
PLANT_TAGS = "plant"
BUCKET_TAGS = "bucket"
PLANT_CSV_HEADERS = ("tag", "cultivar", "batch_code")
BUCKET_SETUP_PENDING = "Bucket tag fields and layout are awaiting confirmation."
COLOR_BG = "#F5F4F1"
COLOR_CARD = "#FFFFFF"
COLOR_INK = "#202722"
COLOR_MUTED = "#66706A"
COLOR_GREEN = "#237451"
COLOR_GREEN_DARK = "#18583D"
COLOR_GREEN_SOFT = "#E8F2EC"
COLOR_BORDER = "#D8DDD9"
COLOR_PREVIEW = "#EEF0ED"
COLOR_DANGER = "#A64B43"

UI_TIGHT_GAP = 4
UI_CONTROL_GAP = 8
UI_SECTION_GAP = 12
UI_WINDOW_INSET = 16
UI_CORNER_RADIUS = 9
UI_COMPACT_BUTTON_HEIGHT = 28

RASTER_WIDTH = 1304  # 163 bytes, matching the proven PRN stream
RASTER_HEIGHT = 2114
BYTES_PER_ROW = RASTER_WIDTH // 8

ALPHANUMERIC = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"


def mm(value: float) -> int:
    return round(value * DOTS_PER_MM)


def count_phrase(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def downloads_folder() -> Path:
    home = Path.home()
    fallback = home / "Downloads"
    # Windows can redirect Downloads away from the profile directory.
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            folder, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
        if isinstance(folder, str):
            redirected = Path(expandvars(folder))
            if redirected.is_absolute() and redirected.is_dir():
                return redirected
    except OSError:
        pass
    return fallback if fallback.is_dir() else home


def read_last_import_folder() -> Path | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PREFERENCES_KEY) as key:
            folder, _ = winreg.QueryValueEx(key, LAST_IMPORT_FOLDER)
        if isinstance(folder, str) and Path(folder).is_absolute():
            return Path(folder)
    except OSError:
        pass
    return None


def remember_import_folder(folder: Path) -> None:
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, PREFERENCES_KEY) as key:
            winreg.SetValueEx(key, LAST_IMPORT_FOLDER, 0, winreg.REG_SZ, str(folder))
    except OSError:
        # A restricted user account can still reuse the folder in this session.
        pass


def make_app_icon(size: int) -> ImageTk.PhotoImage:
    """Create a crisp, self-contained plant-tag icon for the window."""
    scale = 4
    canvas_size = size * scale
    image = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    pad = 3 * scale
    draw.rounded_rectangle(
        (pad, pad, canvas_size - pad, canvas_size - pad),
        radius=14 * scale,
        fill=COLOR_GREEN,
    )
    stem = 4 * scale
    cx = canvas_size // 2
    draw.rounded_rectangle(
        (cx - stem // 2, 23 * scale, cx + stem // 2, 51 * scale),
        radius=stem // 2,
        fill="#F7FBF7",
    )
    draw.ellipse((15 * scale, 17 * scale, 32 * scale, 31 * scale), fill="#B8D7AE")
    draw.ellipse((33 * scale, 13 * scale, 49 * scale, 28 * scale), fill="#DCEAD7")
    draw.rounded_rectangle(
        (18 * scale, 47 * scale, 46 * scale, 53 * scale),
        radius=3 * scale,
        fill="#B8D7AE",
    )
    image = image.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(image)


@dataclass
class Tag:
    tag_id: str
    cultivar: str


class QrV2M:
    """Version 2/M reference encoder retained for comparison.

    Production printing uses :func:`qr_image`, which creates the same fixed
    Version 2/M format through ReportLab's established QR encoder.
    """

    SIZE = 25
    DATA_CODEWORDS = 28
    ECC_CODEWORDS = 16

    @classmethod
    def encode(cls, text: str) -> list[list[bool]]:
        text = text.strip().upper()
        if not text:
            raise ValueError("A Tag ID is required to create a QR code.")
        if len(text) > 38:
            raise ValueError("Tag ID is longer than the supported 38 characters.")
        invalid = sorted(set(text) - set(ALPHANUMERIC))
        if invalid:
            shown = " ".join(repr(ch) for ch in invalid)
            raise ValueError(f"Tag ID contains unsupported QR characters: {shown}")

        bits: list[int] = []

        def append(value: int, length: int) -> None:
            bits.extend((value >> i) & 1 for i in range(length - 1, -1, -1))

        append(0b0010, 4)  # alphanumeric mode
        append(len(text), 9)
        for i in range(0, len(text) - 1, 2):
            append(ALPHANUMERIC.index(text[i]) * 45 + ALPHANUMERIC.index(text[i + 1]), 11)
        if len(text) % 2:
            append(ALPHANUMERIC.index(text[-1]), 6)

        capacity = cls.DATA_CODEWORDS * 8
        bits.extend([0] * min(4, capacity - len(bits)))
        bits.extend([0] * ((-len(bits)) % 8))
        data = [sum(bits[i + j] << (7 - j) for j in range(8)) for i in range(0, len(bits), 8)]
        pad = (0xEC, 0x11)
        while len(data) < cls.DATA_CODEWORDS:
            data.append(pad[(len(data) - ((len(bits) + 7) // 8)) & 1])

        divisor = cls._rs_divisor(cls.ECC_CODEWORDS)
        codewords = data + cls._rs_remainder(data, divisor)
        stream = [((byte >> bit) & 1) for byte in codewords for bit in range(7, -1, -1)]
        stream.extend([0] * 7)  # Version 2 remainder bits

        base, function = cls._function_patterns()
        best: list[list[bool]] | None = None
        best_penalty: int | None = None
        for mask in range(8):
            modules = [row[:] for row in base]
            cls._place_data(modules, function, stream, mask)
            cls._draw_format(modules, mask)
            penalty = cls._penalty(modules)
            if best_penalty is None or penalty < best_penalty:
                best, best_penalty = modules, penalty
        assert best is not None
        return best

    @staticmethod
    def _gf_multiply(x: int, y: int) -> int:
        result = 0
        for i in range(8):
            result ^= x if ((y >> i) & 1) else 0
            x = (x << 1) ^ (0x11D if (x & 0x80) else 0)
        return result & 0xFF

    @classmethod
    def _rs_divisor(cls, degree: int) -> list[int]:
        result = [0] * (degree - 1) + [1]
        root = 1
        for _ in range(degree):
            for j in range(degree):
                result[j] = cls._gf_multiply(result[j], root)
                if j + 1 < degree:
                    result[j] ^= result[j + 1]
            root = cls._gf_multiply(root, 2)
        return result

    @classmethod
    def _rs_remainder(cls, data: list[int], divisor: list[int]) -> list[int]:
        result = [0] * len(divisor)
        for byte in data:
            factor = byte ^ result.pop(0)
            result.append(0)
            for i, coefficient in enumerate(divisor):
                result[i] ^= cls._gf_multiply(coefficient, factor)
        return result

    @classmethod
    def _function_patterns(cls) -> tuple[list[list[bool]], list[list[bool]]]:
        size = cls.SIZE
        modules = [[False] * size for _ in range(size)]
        function = [[False] * size for _ in range(size)]

        def set_function(x: int, y: int, dark: bool) -> None:
            if 0 <= x < size and 0 <= y < size:
                modules[y][x] = dark
                function[y][x] = True

        for i in range(size):
            set_function(6, i, i % 2 == 0)
            set_function(i, 6, i % 2 == 0)

        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    dist = max(abs(dx), abs(dy))
                    set_function(cx + dx, cy + dy, dist not in (2, 4))

        # Version 2 has one non-overlapping alignment pattern.
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                set_function(18 + dx, 18 + dy, max(abs(dx), abs(dy)) != 1)

        # Reserve both format-information copies.  Drawing mask 0 here also
        # marks the fixed dark module as a function module.
        cls._draw_format(modules, 0, set_function)
        return modules, function

    @classmethod
    def _draw_format(cls, modules: list[list[bool]], mask: int, setter=None) -> None:
        size = cls.SIZE
        data = mask  # Error correction M has format bits 00.
        remainder = data
        for _ in range(10):
            remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
        bits = ((data << 10) | remainder) ^ 0x5412

        def put(x: int, y: int, dark: bool) -> None:
            if setter is None:
                modules[y][x] = dark
            else:
                setter(x, y, dark)

        bit = lambda i: ((bits >> i) & 1) != 0
        for i in range(6):
            put(8, i, bit(i))
        put(8, 7, bit(6))
        put(8, 8, bit(7))
        put(7, 8, bit(8))
        for i in range(9, 15):
            put(14 - i, 8, bit(i))

        for i in range(8):
            put(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            put(8, size - 15 + i, bit(i))
        put(8, size - 8, True)

    @classmethod
    def _place_data(
        cls,
        modules: list[list[bool]],
        function: list[list[bool]],
        bits: list[int],
        mask: int,
    ) -> None:
        size = cls.SIZE
        bit_index = 0
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            upward = ((right + 1) & 2) == 0
            for vertical in range(size):
                y = size - 1 - vertical if upward else vertical
                for j in range(2):
                    x = right - j
                    if function[y][x]:
                        continue
                    value = bits[bit_index] != 0 if bit_index < len(bits) else False
                    bit_index += 1
                    modules[y][x] = value ^ cls._mask(mask, x, y)
            right -= 2
        if bit_index != len(bits):
            raise AssertionError(f"QR placement used {bit_index} bits, expected {len(bits)}")

    @staticmethod
    def _mask(mask: int, x: int, y: int) -> bool:
        formulas = (
            (x + y) % 2,
            y % 2,
            x % 3,
            (x + y) % 3,
            (x // 3 + y // 2) % 2,
            (x * y) % 2 + (x * y) % 3,
            ((x * y) % 2 + (x * y) % 3) % 2,
            ((x + y) % 2 + (x * y) % 3) % 2,
        )
        return formulas[mask] == 0

    @classmethod
    def _penalty(cls, modules: list[list[bool]]) -> int:
        size = cls.SIZE
        score = 0
        lines = modules + [[modules[y][x] for y in range(size)] for x in range(size)]
        for line in lines:
            run_color = line[0]
            run_length = 1
            for color in line[1:]:
                if color == run_color:
                    run_length += 1
                    if run_length == 5:
                        score += 3
                    elif run_length > 5:
                        score += 1
                else:
                    run_color, run_length = color, 1
            pattern = "".join("1" if value else "0" for value in line)
            score += 40 * (pattern.count("00001011101") + pattern.count("10111010000"))

        for y in range(size - 1):
            for x in range(size - 1):
                color = modules[y][x]
                if modules[y][x + 1] == color and modules[y + 1][x] == color and modules[y + 1][x + 1] == color:
                    score += 3

        dark = sum(value for row in modules for value in row)
        score += (abs(dark * 20 - size * size * 10) // (size * size)) * 10
        return score


def qr_image(text: str) -> Image.Image:
    text = text.strip().upper()
    if not text:
        raise ValueError("A Tag ID is required to create a QR code.")
    if len(text) > MAX_TAG_ID_LENGTH:
        raise ValueError(f"Tag ID is longer than the supported {MAX_TAG_ID_LENGTH} characters.")
    invalid = sorted(set(text) - set(ALPHANUMERIC))
    if invalid:
        shown = " ".join(repr(ch) for ch in invalid)
        raise ValueError(f"Tag ID contains unsupported QR characters: {shown}")

    # Version 2 with error correction M accommodates the 30-character Tag ID
    # limit in alphanumeric mode. A fixed version keeps every printed QR at the
    # same large, tablet-friendly dimensions.
    encoder = QrCodeWidget(text, barLevel=QR_ERROR_LEVEL, qrVersion=QR_VERSION).qr
    encoder.make()
    if encoder.moduleCount != QR_MATRIX_MODULES:
        raise ValueError("Tag ID cannot be encoded in the approved QR layout.")
    matrix = encoder.modules
    quiet = QR_QUIET_ZONE_MODULES
    side = QR_IMAGE_PIXELS
    image = Image.new("1", (side, side), 1)
    draw = ImageDraw.Draw(image)
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                x0 = (x + quiet) * QR_MODULE_PIXELS
                y0 = (y + quiet) * QR_MODULE_PIXELS
                draw.rectangle(
                    (x0, y0, x0 + QR_MODULE_PIXELS - 1, y0 + QR_MODULE_PIXELS - 1),
                    fill=0,
                )
    return image


def font_path(bold: bool) -> str:
    candidates = (
        (r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf")
        if bold
        else (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\calibri.ttf")
    )
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    raise RuntimeError("No suitable Windows TrueType font was found.")


def fitted_vertical_text(
    text: str,
    max_length: int,
    max_thickness: int,
    max_font: int,
    bold: bool,
) -> Image.Image:
    text = text.strip()
    if not text:
        return Image.new("1", (1, 1), 1)
    draw = ImageDraw.Draw(Image.new("1", (1, 1), 1))
    size = max_font
    while size >= 16:
        font = ImageFont.truetype(font_path(bold), size)
        box = draw.textbbox((0, 0), text, font=font, stroke_width=0)
        if box[2] - box[0] <= max_length and box[3] - box[1] <= max_thickness:
            break
        size -= 1
    else:
        raise ValueError(f'Text is too long to fit: "{text}"')
    width, height = box[2] - box[0] + 4, box[3] - box[1] + 4
    horizontal = Image.new("1", (width, height), 1)
    ImageDraw.Draw(horizontal).text((2 - box[0], 2 - box[1]), text, font=font, fill=0)
    return horizontal.rotate(270, expand=True, fillcolor=1)


def render_tags(tags: list[Tag]) -> Image.Image:
    canvas = Image.new("1", (RASTER_WIDTH, RASTER_HEIGHT), 1)
    physical_x = mm(PHYSICAL_X_MM)
    slot_width = mm(TAG_WIDTH_MM)
    text_top = mm(91.0)
    qr_top = mm(QR_TOP_MM)
    qr = None

    for index, tag in enumerate((tags + [Tag("", "")] * 4)[:4]):
        tag_id = tag.tag_id.strip().upper()
        cultivar = tag.cultivar.strip()
        if not tag_id and not cultivar:
            continue
        if not tag_id:
            raise ValueError(f"Tag {index + 1}: enter a Tag ID.")
        qr = qr_image(tag_id)
        slot_x = physical_x + index * slot_width
        canvas.paste(qr, (slot_x + (slot_width - qr.width) // 2, qr_top))

        available = qr_top - text_top - mm(QR_CLEARANCE_MM)
        id_image = fitted_vertical_text(tag_id, available, mm(6.0), 72, True)
        cultivar_image = fitted_vertical_text(cultivar, available, mm(6.0), 72, False)

        centers = (slot_x + mm(7.5), slot_x + mm(17.5))
        for image, center in ((id_image, centers[0]), (cultivar_image, centers[1])):
            if image.width > 1:
                # Both fields share the same leading edge. When the long tag is
                # viewed horizontally, this is conventional left alignment.
                canvas.paste(image, (center - image.width // 2, text_top))
    return canvas


def draw_dotted_rectangle(
    draw: ImageDraw.ImageDraw,
    bounds: tuple[int, int, int, int],
    *,
    fill: tuple[int, int, int],
    width: int = 2,
    dot: int = 6,
    gap: int = 7,
) -> None:
    """Draw a preview-only dotted rectangle without changing print data."""
    left, top, right, bottom = bounds
    step = dot + gap
    for x in range(left, right + 1, step):
        draw.line((x, top, min(x + dot, right), top), fill=fill, width=width)
        draw.line((x, bottom, min(x + dot, right), bottom), fill=fill, width=width)
    for y in range(top, bottom + 1, step):
        draw.line((left, y, left, min(y + dot, bottom)), fill=fill, width=width)
        draw.line((right, y, right, min(y + dot, bottom)), fill=fill, width=width)


def make_preview(print_image: Image.Image, *, placeholder_from: int | None = None) -> Image.Image:
    # Crop to the physical 100 mm stock and add non-printing guides.
    x0 = mm(PHYSICAL_X_MM)
    physical_width = mm(PHYSICAL_WIDTH_MM)
    tag_height = mm(TAG_HEIGHT_MM)
    preview = print_image.crop((x0, 0, x0 + physical_width, tag_height)).convert("RGB")
    draw = ImageDraw.Draw(preview)
    guide = (195, 205, 215)
    for x_mm in (25, 50, 75):
        x = mm(x_mm)
        draw.line((x, 0, x, preview.height - 1), fill=guide, width=2)
    y = mm(PRINTABLE_START_MM)
    draw.line((0, y, preview.width - 1, y), fill=(80, 145, 210), width=3)
    if placeholder_from is not None:
        placeholder = (135, 165, 145)
        first_blank_slot = max(0, min(4, placeholder_from))
        for index in range(first_blank_slot, 4):
            slot_x = mm(index * TAG_WIDTH_MM)
            # The two tall boxes are the Tag ID and cultivar positions. The
            # square box is the QR position. These exist only in the preview.
            for left_mm, right_mm in ((4.0, 11.0), (14.0, 21.0)):
                draw_dotted_rectangle(
                    draw,
                    (
                        slot_x + mm(left_mm),
                        mm(91.0),
                        slot_x + mm(right_mm),
                        mm(QR_TOP_MM - QR_CLEARANCE_MM),
                    ),
                    fill=placeholder,
                )
            draw_dotted_rectangle(
                draw,
                (
                    slot_x + (mm(TAG_WIDTH_MM) - QR_IMAGE_PIXELS) // 2,
                    mm(QR_TOP_MM),
                    slot_x + (mm(TAG_WIDTH_MM) + QR_IMAGE_PIXELS) // 2,
                    mm(QR_TOP_MM) + QR_IMAGE_PIXELS,
                ),
                fill=placeholder,
            )
    return preview


def build_prn(print_image: Image.Image, copies: int = 1, *, use_printer_settings: bool = False) -> bytes:
    if print_image.mode != "1" or print_image.size != (RASTER_WIDTH, RASTER_HEIGHT):
        raise ValueError("Unexpected print raster format.")
    # Pillow mode 1 uses 1 for white; EZPL raster uses 1 for a printed dot.
    raster = bytes(value ^ 0xFF for value in print_image.tobytes())
    if len(raster) != BYTES_PER_ROW * RASTER_HEIGHT:
        raise AssertionError("Unexpected packed raster size.")
    print_settings = ""
    if not use_printer_settings:
        print_settings = f"^H10\n^S{PRINT_SPEED_IPS}\n^E13\n"
    header = (
        "^Q179,4,0-\n"
        "^W110\n"
        "^AT\n"
        f"{print_settings}"
        "^M0\n"
        "^B0\n"
        "^O0\n"
        "^D0\n"
        f"^P{copies}\n"
        "~Q+0\r"
        "&L\n"
        f"Q0,34,{BYTES_PER_ROW},{RASTER_HEIGHT}\r"
    ).encode("ascii")
    return header + raster + b"\n&E\n"


@dataclass(frozen=True)
class PrinterDetails:
    name: str
    port: str
    status: int
    jobs: int


class WinSystemTime(ctypes.Structure):
    _fields_ = [
        ("wYear", wintypes.WORD),
        ("wMonth", wintypes.WORD),
        ("wDayOfWeek", wintypes.WORD),
        ("wDay", wintypes.WORD),
        ("wHour", wintypes.WORD),
        ("wMinute", wintypes.WORD),
        ("wSecond", wintypes.WORD),
        ("wMilliseconds", wintypes.WORD),
    ]


class WindowsPrinter:
    PRINTER_ENUM_LOCAL = 0x00000002
    PRINTER_ENUM_CONNECTIONS = 0x00000004
    PRINTER_STATUS_ERROR = 0x00000002
    PRINTER_STATUS_OFFLINE = 0x00000080
    PRINTER_STATUS_NOT_AVAILABLE = 0x00001000

    JOB_STATUS_PAUSED = 0x00000001
    JOB_STATUS_ERROR = 0x00000002
    JOB_STATUS_OFFLINE = 0x00000020
    JOB_STATUS_PAPEROUT = 0x00000040
    JOB_STATUS_PRINTED = 0x00000080
    JOB_STATUS_BLOCKED_DEVQ = 0x00000200
    JOB_STATUS_USER_INTERVENTION = 0x00000400
    JOB_STATUS_COMPLETE = 0x00001000

    ERROR_INSUFFICIENT_BUFFER = 122
    ERROR_INVALID_PARAMETER = 87

    class PRINTER_INFO_4W(ctypes.Structure):
        _fields_ = [
            ("pPrinterName", wintypes.LPWSTR),
            ("pServerName", wintypes.LPWSTR),
            ("Attributes", wintypes.DWORD),
        ]

    class DOC_INFO_1W(ctypes.Structure):
        _fields_ = [
            ("pDocName", wintypes.LPWSTR),
            ("pOutputFile", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
        ]

    class PRINTER_INFO_2W(ctypes.Structure):
        _fields_ = [
            ("pServerName", wintypes.LPWSTR),
            ("pPrinterName", wintypes.LPWSTR),
            ("pShareName", wintypes.LPWSTR),
            ("pPortName", wintypes.LPWSTR),
            ("pDriverName", wintypes.LPWSTR),
            ("pComment", wintypes.LPWSTR),
            ("pLocation", wintypes.LPWSTR),
            ("pDevMode", ctypes.c_void_p),
            ("pSepFile", wintypes.LPWSTR),
            ("pPrintProcessor", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
            ("pParameters", wintypes.LPWSTR),
            ("pSecurityDescriptor", ctypes.c_void_p),
            ("Attributes", wintypes.DWORD),
            ("Priority", wintypes.DWORD),
            ("DefaultPriority", wintypes.DWORD),
            ("StartTime", wintypes.DWORD),
            ("UntilTime", wintypes.DWORD),
            ("Status", wintypes.DWORD),
            ("cJobs", wintypes.DWORD),
            ("AveragePPM", wintypes.DWORD),
        ]

    class JOB_INFO_1W(ctypes.Structure):
        _fields_ = [
            ("JobId", wintypes.DWORD),
            ("pPrinterName", wintypes.LPWSTR),
            ("pMachineName", wintypes.LPWSTR),
            ("pUserName", wintypes.LPWSTR),
            ("pDocument", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
            ("pStatus", wintypes.LPWSTR),
            ("Status", wintypes.DWORD),
            ("Priority", wintypes.DWORD),
            ("Position", wintypes.DWORD),
            ("TotalPages", wintypes.DWORD),
            ("PagesPrinted", wintypes.DWORD),
            ("Submitted", WinSystemTime),
        ]

    @classmethod
    def list(cls) -> list[str]:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        needed = wintypes.DWORD()
        returned = wintypes.DWORD()
        flags = cls.PRINTER_ENUM_LOCAL | cls.PRINTER_ENUM_CONNECTIONS
        winspool.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(needed), ctypes.byref(returned))
        if not needed.value:
            return []
        buffer = ctypes.create_string_buffer(needed.value)
        if not winspool.EnumPrintersW(
            flags,
            None,
            4,
            buffer,
            needed.value,
            ctypes.byref(needed),
            ctypes.byref(returned),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        array = ctypes.cast(buffer, ctypes.POINTER(cls.PRINTER_INFO_4W))
        return sorted({array[i].pPrinterName for i in range(returned.value)}, key=str.casefold)

    @staticmethod
    def is_compatible_name(printer_name: str) -> bool:
        normalized = "".join(character for character in printer_name.upper() if character.isalnum())
        return "CAB" in normalized and "MACH1300" in normalized and "PRNCAPTURE" not in normalized

    @classmethod
    def details(cls, printer_name: str) -> PrinterDetails:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(handle), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            needed = wintypes.DWORD()
            winspool.GetPrinterW(handle, 2, None, 0, ctypes.byref(needed))
            if not needed.value:
                raise ctypes.WinError(ctypes.get_last_error())
            buffer = ctypes.create_string_buffer(needed.value)
            if not winspool.GetPrinterW(handle, 2, buffer, needed.value, ctypes.byref(needed)):
                raise ctypes.WinError(ctypes.get_last_error())
            info = ctypes.cast(buffer, ctypes.POINTER(cls.PRINTER_INFO_2W)).contents
            return PrinterDetails(
                info.pPrinterName or printer_name,
                info.pPortName or "",
                int(info.Status),
                int(info.cJobs),
            )
        finally:
            winspool.ClosePrinter(handle)

    @classmethod
    def _usb_device_present(cls, port_name: str) -> bool:
        port = port_name.split(",", 1)[0].strip().upper()
        if not port.startswith("USB"):
            return False
        registry_path = rf"SYSTEM\CurrentControlSet\Control\Print\Monitors\USB Monitor\Ports\{port}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, registry_path) as key:
                device_id, _ = winreg.QueryValueEx(key, "Device Id")
        except OSError:
            return False
        cfgmgr = ctypes.WinDLL("cfgmgr32.dll")
        device_instance = wintypes.DWORD()
        # CM_LOCATE_DEVNODE_NORMAL finds only devices currently present. Using
        # the phantom flag would incorrectly include an unplugged USB printer.
        result = cfgmgr.CM_Locate_DevNodeW(ctypes.byref(device_instance), device_id, 0)
        return result == 0

    @classmethod
    def is_connected(cls, printer_name: str) -> bool:
        if not cls.is_compatible_name(printer_name):
            return False
        try:
            details = cls.details(printer_name)
        except OSError:
            return False
        unavailable = cls.PRINTER_STATUS_ERROR | cls.PRINTER_STATUS_OFFLINE | cls.PRINTER_STATUS_NOT_AVAILABLE
        return not (details.status & unavailable) and cls._usb_device_present(details.port)

    @classmethod
    def list_compatible(cls) -> list[str]:
        return [name for name in cls.list() if cls.is_compatible_name(name) and cls.is_connected(name)]

    @classmethod
    def _job_status(cls, printer_name: str, job_id: int) -> tuple[int, str] | None:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(handle), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            needed = wintypes.DWORD()
            if not winspool.GetJobW(handle, job_id, 1, None, 0, ctypes.byref(needed)):
                error = ctypes.get_last_error()
                if error == cls.ERROR_INVALID_PARAMETER:
                    return None
                if error != cls.ERROR_INSUFFICIENT_BUFFER:
                    raise ctypes.WinError(error)
            buffer = ctypes.create_string_buffer(needed.value)
            if not winspool.GetJobW(handle, job_id, 1, buffer, needed.value, ctypes.byref(needed)):
                error = ctypes.get_last_error()
                if error == cls.ERROR_INVALID_PARAMETER:
                    return None
                raise ctypes.WinError(error)
            info = ctypes.cast(buffer, ctypes.POINTER(cls.JOB_INFO_1W)).contents
            return int(info.Status), info.pStatus or ""
        finally:
            winspool.ClosePrinter(handle)

    @classmethod
    def _wait_for_job(cls, printer_name: str, job_id: int, timeout: float = 8.0) -> None:
        deadline = time.monotonic() + timeout
        failed = (
            cls.JOB_STATUS_PAUSED
            | cls.JOB_STATUS_ERROR
            | cls.JOB_STATUS_OFFLINE
            | cls.JOB_STATUS_PAPEROUT
            | cls.JOB_STATUS_BLOCKED_DEVQ
            | cls.JOB_STATUS_USER_INTERVENTION
        )
        while time.monotonic() < deadline:
            if not cls.is_connected(printer_name):
                raise OSError("The CAB MACH1/300 disconnected before Windows completed the print job.")
            job = cls._job_status(printer_name, job_id)
            if job is None:
                return
            status, status_text = job
            if status & failed:
                detail = status_text or "Windows reports that the printer needs attention."
                raise OSError(detail)
            if status & (cls.JOB_STATUS_PRINTED | cls.JOB_STATUS_COMPLETE):
                return
            time.sleep(0.2)
        raise OSError("Windows accepted the job but did not confirm that it left the print queue.")

    @classmethod
    def send_raw(cls, printer_name: str, data: bytes) -> None:
        if not cls.is_compatible_name(printer_name):
            raise ValueError("Direct printing is restricted to a CAB MACH1/300 printer queue.")
        if not cls.is_connected(printer_name):
            raise OSError("The CAB MACH1/300 is not physically connected by USB.")
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(handle), None):
            raise ctypes.WinError(ctypes.get_last_error())
        document_started = page_started = False
        job_id = 0
        try:
            info = cls.DOC_INFO_1W("Plant Tags", None, "RAW")
            job_id = int(winspool.StartDocPrinterW(handle, 1, ctypes.byref(info)))
            if not job_id:
                raise ctypes.WinError(ctypes.get_last_error())
            document_started = True
            if not winspool.StartPagePrinter(handle):
                raise ctypes.WinError(ctypes.get_last_error())
            page_started = True
            written = wintypes.DWORD()
            buffer = ctypes.create_string_buffer(data)
            if not winspool.WritePrinter(handle, buffer, len(data), ctypes.byref(written)):
                raise ctypes.WinError(ctypes.get_last_error())
            if written.value != len(data):
                raise OSError(f"Only {written.value} of {len(data)} bytes reached the printer queue.")
        finally:
            if page_started:
                winspool.EndPagePrinter(handle)
            if document_started:
                winspool.EndDocPrinter(handle)
            winspool.ClosePrinter(handle)
        cls._wait_for_job(printer_name, job_id)


@dataclass
class InputRow:
    frame: ttk.Frame
    number_label: ttk.Label
    batch_code_var: tk.StringVar
    cultivar_var: tk.StringVar
    start_var: tk.StringVar
    quantity_var: tk.StringVar


@dataclass(frozen=True)
class CsvRecord:
    tag: Tag
    batch_code: str
    line_number: int


def validate_tag_id(tag_id: str, context: str) -> None:
    if not tag_id:
        raise ValueError(f"{context}: Tag ID is empty.")
    if tag_id != tag_id.upper():
        raise ValueError(f"{context}: Tag ID must use upper-case letters.")
    if len(tag_id) > MAX_TAG_ID_LENGTH:
        raise ValueError(f"{context}: Tag ID exceeds the {MAX_TAG_ID_LENGTH}-character maximum.")
    invalid = sorted(set(tag_id) - set(ALPHANUMERIC))
    if invalid:
        shown = " ".join(repr(ch) for ch in invalid)
        raise ValueError(f"{context}: unsupported Tag ID character(s): {shown}")


def validate_tag_for_batch(tag_id: str, batch_code: str, context: str) -> None:
    validate_tag_id(tag_id, context)
    if not batch_code:
        raise ValueError(f"{context}: batch_code is empty.")
    if batch_code != batch_code.upper():
        raise ValueError(f"{context}: batch_code must use upper-case letters.")
    invalid_batch = sorted(set(batch_code) - set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-"))
    if invalid_batch:
        shown = " ".join(repr(ch) for ch in invalid_batch)
        raise ValueError(f"{context}: unsupported batch_code character(s): {shown}")
    prefix = f"SF-PLANT-{batch_code}-"
    if not tag_id.startswith(prefix):
        raise ValueError(f"{context}: Tag ID must start with {prefix}")
    suffix = tag_id[len(prefix) :]
    if len(suffix) != 3 or not suffix.isdigit():
        raise ValueError(f"{context}: Tag ID must end in a 3-digit plant number.")


def read_plant_csv_rows(reader: csv.DictReader, columns: dict[str, str]) -> list[CsvRecord]:
    records: list[CsvRecord] = []
    for row in reader:
        if None in row:
            raise ValueError(
                f"CSV line {reader.line_num}: more values than headers; quote any field containing a comma."
            )
        raw_values = ["" if value is None else value for value in row.values()]
        if not any(value.strip() for value in raw_values):
            continue
        line = reader.line_num
        tag_id = (row.get(columns["tag"]) or "").strip()
        cultivar = (row.get(columns["cultivar"]) or "").strip()
        batch_code = (row.get(columns["batch_code"]) or "").strip()
        context = f"CSV line {line}"
        if not cultivar:
            raise ValueError(f"{context}: cultivar is empty.")
        # The farm app owns the plant data. Validate what the printer needs.
        validate_tag_id(tag_id, context)
        records.append(CsvRecord(Tag(tag_id, cultivar), batch_code, line))

    if not records:
        raise ValueError("The CSV contains no plant rows.")
    return records


CSV_LABEL_FORMATS = {
    PLANT_TAGS: (PLANT_CSV_HEADERS, read_plant_csv_rows),
}


def read_label_csv(path: Path) -> tuple[str, list[CsvRecord]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("The CSV has no header row.")
        columns: dict[str, str] = {}
        for header in reader.fieldnames:
            key = header.strip().lower()
            if not key:
                continue
            if key in columns:
                raise ValueError(f"Duplicate CSV header: {key}.")
            columns[key] = header
        matches = [kind for kind, (required, _) in CSV_LABEL_FORMATS.items() if set(required) <= columns.keys()]
        if not matches:
            raise ValueError("CSV headers do not match a supported label type. Plant tags require tag, cultivar and batch_code.")
        if len(matches) > 1:
            raise ValueError("The CSV headers match more than one label type. Use the export for a single label type.")
        label_type = matches[0]
        _, read_rows = CSV_LABEL_FORMATS[label_type]
        return label_type, read_rows(reader, columns)


@lru_cache(maxsize=16)
def rounded_corner_masks(radius: int) -> tuple[Image.Image, ...]:
    """Antialias the corner at high resolution and reuse it at any panel size."""
    diameter = 2 * radius
    scale = 8
    sample = Image.new("L", (diameter * scale, diameter * scale))
    ImageDraw.Draw(sample).ellipse((0, 0, sample.width - 1, sample.height - 1), fill=255)
    corner = sample.resize((diameter, diameter), Image.Resampling.BOX).crop((0, 0, radius, radius))
    return (
        corner,
        corner.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
        corner.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
        corner.transpose(Image.Transpose.ROTATE_180),
    )


def paint_rounded_fill(
    image: Image.Image, bounds: tuple[int, int, int, int], radius: int, color: str,
) -> None:
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return
    radius = min(radius, width // 2, height // 2)
    if radius <= 0:
        image.paste(color, bounds)
        return
    if width > 2 * radius:
        image.paste(color, (left + radius, top, right - radius, bottom))
    if height > 2 * radius:
        image.paste(color, (left, top + radius, right, bottom - radius))
    corners = ((left, top), (right - radius, top), (left, bottom - radius), (right - radius, bottom - radius))
    tile = Image.new("RGB", (radius, radius), color)
    for position, mask in zip(corners, rounded_corner_masks(radius), strict=True):
        image.paste(tile, position, mask)


def paint_rounded_surface(
    image: Image.Image, bounds: tuple[int, int, int, int], fill: str, outline: str,
    *, radius: int = UI_CORNER_RADIUS, stroke: int = 1,
) -> None:
    left, top, right, bottom = bounds
    paint_rounded_fill(image, bounds, radius, outline)
    paint_rounded_fill(
        image, (left + stroke, top + stroke, right - stroke, bottom - stroke), radius - stroke, fill,
    )


def draw_chevron(draw: ImageDraw.ImageDraw, x: float, y: float, direction: int, scale: int) -> None:
    draw.line(
        ((x - 3) * scale, (y - direction) * scale,
         x * scale, (y + direction * 2) * scale,
         (x + 3) * scale, (y - direction) * scale),
        fill=COLOR_GREEN_DARK, width=round(1.5 * scale), joint="curve",
    )


def configure_spinbox_style(style: ttk.Style, master: tk.Misc) -> ImageTk.PhotoImage:
    """Draw the step buttons while retaining the themed spinbox's native bindings."""
    width = 22
    height = RoundedField.HEIGHT - 2 * RoundedField.STEPPER_INSET
    # The arrow panel's outer right corners share the field border's centre.
    radius = RoundedField.CORNER_RADIUS - (RoundedField.STEPPER_INSET - RoundedField.BORDER_INSET)
    scale = 8
    artwork = Image.new("RGB", (width * scale, height * scale), COLOR_CARD)
    draw = ImageDraw.Draw(artwork)
    draw.rounded_rectangle(
        (0, 0, width * scale - 1, height * scale - 1), radius=radius * scale,
        fill=COLOR_GREEN_SOFT,
    )
    middle_y = height * scale // 2
    draw.line((4 * scale, middle_y, (width - 4) * scale, middle_y), fill=COLOR_BORDER, width=scale)
    draw_chevron(draw, width / 2, height / 4, -1, scale)
    draw_chevron(draw, width / 2, height * 3 / 4, 1, scale)
    buttons = ImageTk.PhotoImage(artwork.resize((width, height), Image.Resampling.BOX), master=master)
    style.element_create("Studio.spinbutton", "image", buttons)
    style.layout("RoundedField.TSpinbox", [
        ("Studio.spinbutton", {"side": "right", "sticky": "e"}),
        ("Spinbox.textarea", {"sticky": "nsew"}),
    ])
    style.configure(
        "RoundedField.TSpinbox", background=COLOR_CARD, fieldbackground=COLOR_CARD,
        foreground=COLOR_INK, insertcolor=COLOR_INK, selectbackground="#BFDCCB",
        selectforeground=COLOR_INK, font=("Segoe UI", 10),
    )
    return buttons


def configure_output_choice_style(style: ttk.Style, master: tk.Misc) -> ImageTk.PhotoImage:
    width, height, scale = 22, 20, 8
    artwork = Image.new("RGB", (width * scale, height * scale), COLOR_CARD)
    draw_chevron(ImageDraw.Draw(artwork), width / 2, height / 2, 1, scale)
    arrow = ImageTk.PhotoImage(artwork.resize((width, height), Image.Resampling.BOX), master=master)
    style.element_create("Studio.downarrow", "image", arrow)
    style.layout("Output.TCombobox", [
        ("Studio.downarrow", {"side": "right", "sticky": "e"}),
        ("Combobox.textarea", {"sticky": "nsew"}),
    ])
    style.configure(
        "Output.TCombobox", background=COLOR_CARD, fieldbackground=COLOR_CARD,
        foreground=COLOR_INK, selectbackground=COLOR_CARD, selectforeground=COLOR_INK,
    )
    return arrow


class RoundedField(tk.Canvas):
    """A native input inside a consistent rounded field shell."""

    HEIGHT = 36
    CORNER_RADIUS = UI_CORNER_RADIUS
    BORDER_INSET = 1
    STEPPER_INSET = 5

    def __init__(
        self,
        master,
        *,
        textvariable: tk.StringVar,
        width: int = 120,
        kind: str = "text",
        from_: int = 1,
        to: int = 999,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=self.HEIGHT,
            background=COLOR_CARD,
            highlightthickness=0,
            borderwidth=0,
            cursor="xterm",
            takefocus=False,
        )
        self._right_inset = 11 if kind == "text" else self.STEPPER_INSET
        self._vertical_inset = self.STEPPER_INSET
        self._shell_image: ImageTk.PhotoImage | None = None
        self._shell = self.create_image(0, 0, anchor="nw")
        if kind == "number":
            self.field = ttk.Spinbox(
                self, textvariable=textvariable, from_=from_, to=to,
                style="RoundedField.TSpinbox", cursor="hand2",
            )
        elif kind == "choice":
            self.field = ttk.Combobox(
                self, textvariable=textvariable, state="readonly",
                style="Output.TCombobox", exportselection=False, cursor="hand2",
            )
        else:
            self.field = tk.Entry(
                self, textvariable=textvariable, relief="flat", borderwidth=0, highlightthickness=0,
                background=COLOR_CARD, foreground=COLOR_INK, insertbackground=COLOR_INK,
                selectbackground="#BFDCCB", font=("Segoe UI", 10),
            )
        self._window = self.create_window(11, self.HEIGHT / 2, window=self.field, anchor="w")
        self.bind("<Configure>", self._resize)
        self.bind("<Button-1>", lambda _event: self.field.focus_set())
        self.field.bind("<FocusIn>", lambda _event: self._draw(True))
        self.field.bind("<FocusOut>", lambda _event: self._draw(False))
        self._draw(False)

    def _draw(self, focused: bool) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 5:
            return
        artwork = Image.new("RGB", (width, height), COLOR_CARD)
        # Thicken the focus border outward so the inner gap stays fixed.
        outer = self.BORDER_INSET - int(focused)
        paint_rounded_surface(
            artwork, (outer, outer, width - outer, height - outer),
            COLOR_CARD, COLOR_GREEN if focused else COLOR_BORDER,
            radius=self.CORNER_RADIUS + int(focused), stroke=1 + int(focused),
        )
        self._shell_image = ImageTk.PhotoImage(artwork, master=self)
        self.itemconfigure(self._shell, image=self._shell_image)

    def _resize(self, event) -> None:
        self.coords(self._window, 11, event.height / 2)
        self.itemconfigure(
            self._window, width=max(1, event.width - 11 - self._right_inset),
            height=max(1, event.height - 2 * self._vertical_inset),
        )
        self._draw(self.field.focus_get() == self.field)


class RoundedButton(tk.Canvas):
    PALE_RED = "#F6E4E1"

    def __init__(
        self,
        master,
        *,
        text: str,
        command,
        width: int,
        height: int = 38,
        kind: str = "secondary",
        canvas_bg: str = COLOR_CARD,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            background=canvas_bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
            takefocus=True,
        )
        self._text = text
        self._command = command
        self._kind = kind
        self._state = "normal"
        self._hovered = False
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.bind("<Configure>", lambda _event: self._draw())
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self._draw()

    def _palette(self) -> tuple[str, str, str]:
        if self._state == "disabled":
            return "#E5EAE6", "#9AA49E", "#E5EAE6"
        if self._kind == "primary":
            return (
                COLOR_GREEN_DARK if self._hovered else COLOR_GREEN,
                "#FFFFFF",
                COLOR_GREEN_DARK if self._hovered else COLOR_GREEN,
            )
        if self._kind == "danger":
            return (
                "#A83F38" if self._hovered else "#C14D45",
                "#FFFFFF",
                "#A83F38" if self._hovered else "#C14D45",
            )
        return (
            COLOR_GREEN_SOFT if self._hovered else COLOR_CARD,
            COLOR_GREEN_DARK,
            "#BCD0C1" if self._hovered else COLOR_BORDER,
        )

    def _draw(self) -> None:
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 5:
            return
        fill, text_color, outline = self._palette()
        focused = self._state != "disabled" and self.focus_get() == self
        artwork = Image.new("RGB", (width, height), self.cget("background"))
        paint_rounded_surface(
            artwork, (1, 1, width - 1, height - 1), fill, text_color if focused else outline,
            stroke=2 if focused else 1,
        )
        self._face = ImageTk.PhotoImage(artwork, master=self)
        self.create_image(0, 0, image=self._face, anchor="nw")
        self.create_text(
            width / 2,
            height / 2,
            text=self._text,
            fill=text_color,
            font=("Segoe UI Semibold", 9),
        )

    def _enter(self, _event=None) -> None:
        if self._state != "disabled":
            self._hovered = True
            self._draw()

    def _leave(self, _event=None) -> None:
        self._hovered = False
        self._draw()

    def _click(self, _event=None) -> str:
        if self._state != "disabled" and self._command is not None:
            self.focus_set()
            self._command()
        return "break"

    def configure(self, cnf=None, **kwargs):
        if cnf is not None:
            return super().configure(cnf, **kwargs)
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
        if "state" in kwargs:
            self._state = str(kwargs.pop("state"))
            self.configure(cursor="" if self._state == "disabled" else "hand2")
        result = super().configure(**kwargs) if kwargs else None
        self._draw()
        return result

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        return super().cget(key)


class ToggleSwitch(tk.Canvas):
    """A switch with its caption supplied as a separate, passive label."""

    TRACK_HEIGHT = 20
    THUMB_PADDING = 3
    FOCUS_GAP = 1
    FOCUS_BORDER = 1
    RENDER_SCALE = 8

    def __init__(self, master, variable: tk.BooleanVar) -> None:
        super().__init__(
            master, width=46, height=26, background=COLOR_CARD,
            highlightthickness=0, borderwidth=0, cursor="hand2", takefocus=True,
        )
        self.variable = variable
        self._image: ImageTk.PhotoImage | None = None
        self._artwork = self.create_image(0, 0, anchor="nw")
        self.bind("<ButtonRelease-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        for event in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(event, self._draw)

    def _toggle(self, _event) -> str:
        self.focus_set()
        self.variable.set(not self.variable.get())
        self._draw()
        return "break"

    def _draw(self, _event=None) -> None:
        selected = self.variable.get()
        width, height = self.winfo_width(), self.winfo_height()
        radius = self.TRACK_HEIGHT / 2
        focus_padding = self.FOCUS_GAP + self.FOCUS_BORDER
        edge = focus_padding + 1
        if width <= self.TRACK_HEIGHT + 2 * edge or height < self.TRACK_HEIGHT + 2 * edge:
            return

        # Render the concentric curves above screen resolution, then antialias them together.
        scale = self.RENDER_SCALE
        artwork = Image.new("RGB", (width * scale, height * scale), COLOR_CARD)
        draw = ImageDraw.Draw(artwork)
        middle = height / 2

        def draw_capsule(expand: int, color: str) -> None:
            capsule_radius = radius + expand
            left = (edge - expand) * scale
            top = round((middle - capsule_radius) * scale)
            right = (width - edge + expand) * scale - 1
            bottom = round((middle + capsule_radius) * scale) - 1
            draw.rounded_rectangle(
                (left, top, right, bottom),
                radius=round(capsule_radius * scale),
                fill=color,
            )

        if self.focus_get() == self:
            draw_capsule(focus_padding, COLOR_GREEN_DARK)
            draw_capsule(self.FOCUS_GAP, COLOR_CARD)
        draw_capsule(0, COLOR_GREEN if selected else "#758079")

        thumb_inset = edge + radius
        thumb = width - thumb_inset if selected else thumb_inset
        thumb_radius = radius - self.THUMB_PADDING
        thumb_bounds = (
            round((thumb - thumb_radius) * scale),
            round((middle - thumb_radius) * scale),
            round((thumb + thumb_radius) * scale) - 1,
            round((middle + thumb_radius) * scale) - 1,
        )
        draw.ellipse(thumb_bounds, fill=COLOR_CARD)
        # Area averaging keeps thin borders crisp and prevents ringing beyond the edges.
        self._image = ImageTk.PhotoImage(artwork.resize((width, height), Image.Resampling.BOX), master=self)
        self.itemconfigure(self._artwork, image=self._image)


class SegmentedControl(tk.Canvas):
    def __init__(self, master, options: list[tuple[str, str]], command) -> None:
        super().__init__(
            master,
            height=40,
            background=COLOR_CARD,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
            takefocus=True,
        )
        self.options = options
        self.command = command
        self.value = options[0][1]
        self.bind("<Configure>", lambda _event: self._draw())
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Left>", lambda _event: self._move(-1))
        self.bind("<Right>", lambda _event: self._move(1))

    def set(self, value: str, *, notify: bool = False) -> None:
        if value not in {option_value for _, option_value in self.options}:
            raise ValueError(f"Unknown segment: {value}")
        self.value = value
        self._draw()
        if notify:
            self.command(value)

    def _click(self, event) -> None:
        self.focus_set()
        segment_width = max(1, self.winfo_width() / len(self.options))
        index = min(len(self.options) - 1, int(event.x / segment_width))
        self.set(self.options[index][1], notify=True)

    def _move(self, step: int) -> str:
        values = [value for _, value in self.options]
        index = (values.index(self.value) + step) % len(values)
        self.set(values[index], notify=True)
        return "break"

    def _draw(self) -> None:
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 5:
            return
        inset = 3
        artwork = Image.new("RGB", (width, height), COLOR_CARD)
        paint_rounded_surface(
            artwork, (1, 1, width - 1, height - 1), "#EEF3EF",
            COLOR_GREEN_DARK if self.focus_get() == self else COLOR_BORDER,
        )
        segment_width = (width - 2) / len(self.options)
        index = next(index for index, (_, value) in enumerate(self.options) if value == self.value)
        left = 1 + round(index * segment_width)
        right = 1 + round((index + 1) * segment_width)
        paint_rounded_surface(
            artwork, (left + inset, 1 + inset, right - inset, height - 1 - inset),
            COLOR_CARD, "#C8D8CC", radius=UI_CORNER_RADIUS - inset,
        )
        self._face = ImageTk.PhotoImage(artwork, master=self)
        self.create_image(0, 0, image=self._face, anchor="nw")
        for index, (label, value) in enumerate(self.options):
            self.create_text(
                1 + (index + 0.5) * segment_width,
                height / 2,
                text=label,
                fill=COLOR_GREEN_DARK if value == self.value else COLOR_MUTED,
                font=("Segoe UI Semibold", 9),
            )


class RoundedPanel(tk.Canvas):
    CONTENT_INSET = UI_CONTROL_GAP

    def __init__(
        self, master, *, height: int = 76, background: str = COLOR_CARD,
        fill: str = COLOR_GREEN_SOFT, outline: str = "#D4E3D6",
    ) -> None:
        super().__init__(
            master,
            height=height,
            background=background,
            highlightthickness=0,
            borderwidth=0,
        )
        self._fill = fill
        self._outline = outline
        self._face = None
        self._surface = self.create_image(0, 0, anchor="nw")
        self.content = tk.Frame(self, background=fill)
        self._window = self.create_window(self.CONTENT_INSET, self.CONTENT_INSET, window=self.content, anchor="nw")
        self.bind("<Configure>", self._resize)

    def _resize(self, event) -> None:
        artwork = Image.new("RGB", (event.width, event.height), self.cget("background"))
        paint_rounded_surface(artwork, (1, 1, event.width - 1, event.height - 1), self._fill, self._outline)
        self._face = ImageTk.PhotoImage(artwork, master=self)
        self.itemconfigure(self._surface, image=self._face)
        inset = self.CONTENT_INSET
        self.itemconfigure(
            self._window, width=max(1, event.width - 2 * inset), height=max(1, event.height - 2 * inset),
        )


class RoundedCard(RoundedPanel):
    """A responsive white content card with a rounded outer silhouette."""

    CONTENT_INSET = UI_SECTION_GAP

    def __init__(self, master, *, height: int) -> None:
        super().__init__(master, height=height, background=COLOR_BG, fill=COLOR_CARD, outline=COLOR_BORDER)


class RoundedProgress(tk.Canvas):
    def __init__(self, master) -> None:
        super().__init__(master, height=9, background=COLOR_GREEN_SOFT, highlightthickness=0)
        self._fraction = 0.0
        self._face = None
        self._track = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", self._draw)

    def set_progress(self, completed: int, total: int) -> None:
        self._fraction = max(0, min(1, completed / max(1, total)))
        self._draw()

    def _draw(self, _event=None) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        artwork = Image.new("RGB", (width, height), COLOR_GREEN_SOFT)
        paint_rounded_fill(artwork, (0, 0, width, height), UI_CORNER_RADIUS, "#CCDED2")
        paint_rounded_fill(artwork, (0, 0, round(width * self._fraction), height), UI_CORNER_RADIUS, COLOR_GREEN)
        self._face = ImageTk.PhotoImage(artwork, master=self)
        self.itemconfigure(self._track, image=self._face)


class PlantTagApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        window_width = min(1120, max(900, round(screen_width * 0.78)))
        window_height = min(700, max(640, round(screen_height * 0.78)))
        window_x = max(0, (screen_width - window_width) // 2)
        window_y = max(0, (screen_height - window_height) // 2)
        self.geometry(f"{window_width}x{window_height}+{window_x}+{window_y}")
        self.minsize(min(900, window_width), min(640, window_height))
        self.configure(background=COLOR_BG)
        self._configure_style()
        self.app_icon = make_app_icon(64)
        self.header_icon = make_app_icon(44)
        self.iconphoto(True, self.app_icon)
        self.printer_var = tk.StringVar()
        self.use_printer_settings = tk.BooleanVar(value=True)
        self.printer_options = [SAVE_DESTINATION]
        self.printer_combo: ttk.Combobox | None = None
        self.output_settings_window: tk.Toplevel | None = None
        self.label_type = PLANT_TAGS
        self.plant_source = "sequence"
        self.last_import_folder = read_last_import_folder()
        self.job_ready = False
        self.destination_ready = False
        self.printer_status_var = tk.StringVar(value="Checking for a compatible CAB MACH1/300…")
        self.output_destination_var = tk.StringVar(value="Checking available output…")
        self.output_hint_var = tk.StringVar(value="Complete label preparation to enable output.")
        self.status_var = tk.StringVar(value="Generate a batch or load a farm-app CSV.")
        self.progress_var = tk.StringVar(value="Ready")
        self.csv_file_var = tk.StringVar()
        self.csv_summary_var = tk.StringVar()
        self.input_rows: list[InputRow] = []
        self.csv_records: list[CsvRecord] = []
        self.preview_sources: list[Image.Image] = []
        self.preview_photos: list[ImageTk.PhotoImage] = []
        self.preview_total_rows = 0
        self.preview_after_id: str | None = None
        self.printer_poll_after_id: str | None = None
        self.adjusting_rows = False
        self.cancel_event = threading.Event()
        self.print_thread: threading.Thread | None = None
        self.last_submitted_row = 0
        self.completed_tags = 0
        self._build_ui()
        self.bind("<Button-1>", self._clear_focus_on_background, add="+")
        self.add_input_row()
        self.refresh_printers()
        self.printer_poll_after_id = self.after(2500, self.poll_printers)
        self.after(200, lambda: self.preview(quiet=True))
        self.protocol("WM_DELETE_WINDOW", self.close_app)

    @staticmethod
    def _clear_focus_on_background(event) -> None:
        widget = event.widget
        passive_surfaces = (tk.Frame, ttk.Frame, tk.Label, ttk.Label, RoundedPanel, RoundedProgress)
        window = widget.winfo_toplevel()
        if widget is window or type(widget) is tk.Canvas or isinstance(widget, passive_surfaces):
            window.focus_set()

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", font=("Segoe UI", 10), foreground=COLOR_INK)
        style.configure("App.TFrame", background=COLOR_BG)
        style.configure("Card.TFrame", background=COLOR_CARD)
        style.configure("Pane.TFrame", background=COLOR_CARD)
        style.configure("App.TLabel", background=COLOR_BG, foreground=COLOR_INK)
        style.configure("Card.TLabel", background=COLOR_CARD, foreground=COLOR_INK)
        style.configure(
            "AppTitle.TLabel",
            background=COLOR_BG,
            foreground=COLOR_GREEN_DARK,
            font=("Segoe UI Semibold", 20),
        )
        style.configure(
            "AppSubtitle.TLabel",
            background=COLOR_BG,
            foreground=COLOR_MUTED,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Section.TLabel",
            background=COLOR_CARD,
            foreground=COLOR_INK,
            font=("Segoe UI Semibold", 12),
        )
        style.configure(
            "TabTitle.TLabel",
            background=COLOR_CARD,
            foreground=COLOR_GREEN_DARK,
            font=("Segoe UI Semibold", 11),
        )
        style.configure(
            "Muted.TLabel",
            background=COLOR_CARD,
            foreground=COLOR_MUTED,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Column.TLabel",
            background=COLOR_CARD,
            foreground=COLOR_MUTED,
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "Status.TLabel",
            background=COLOR_CARD,
            foreground=COLOR_GREEN,
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "Warning.TLabel",
            background=COLOR_CARD,
            foreground="#9A5A16",
            font=("Segoe UI Semibold", 9),
        )
        style.configure("Footer.TFrame", background=COLOR_GREEN_SOFT)
        style.configure(
            "FooterTitle.TLabel",
            background=COLOR_GREEN_SOFT,
            foreground=COLOR_GREEN_DARK,
            font=("Segoe UI Semibold", 11),
        )
        style.configure(
            "FooterMuted.TLabel",
            background=COLOR_GREEN_SOFT,
            foreground=COLOR_MUTED,
            font=("Segoe UI", 9),
        )
        style.configure(
            "FooterStatus.TLabel",
            background=COLOR_GREEN_SOFT,
            foreground=COLOR_GREEN_DARK,
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "FooterWarning.TLabel",
            background=COLOR_GREEN_SOFT,
            foreground="#9A5A16",
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "Primary.TButton",
            padding=(16, 9),
            background=COLOR_GREEN,
            foreground="#FFFFFF",
            bordercolor=COLOR_GREEN,
            lightcolor=COLOR_GREEN,
            darkcolor=COLOR_GREEN,
            font=("Segoe UI Semibold", 10),
        )
        style.map(
            "Primary.TButton",
            background=[("active", COLOR_GREEN_DARK), ("disabled", "#AFC2B7")],
            foreground=[("disabled", "#F4F7F5")],
        )
        style.configure(
            "Secondary.TButton",
            padding=(13, 8),
            background=COLOR_CARD,
            foreground=COLOR_GREEN_DARK,
            bordercolor=COLOR_BORDER,
            lightcolor=COLOR_CARD,
            darkcolor=COLOR_CARD,
            font=("Segoe UI Semibold", 9),
        )
        style.map("Secondary.TButton", background=[("active", COLOR_GREEN_SOFT)])
        style.configure(
            "Danger.TButton",
            padding=(13, 8),
            background="#FFF7F5",
            foreground=COLOR_DANGER,
            bordercolor="#E9C9C5",
            font=("Segoe UI Semibold", 9),
        )
        style.map("Danger.TButton", background=[("active", "#F8E2DF")])
        style.configure(
            "TEntry",
            padding=7,
            fieldbackground="#FFFFFF",
            bordercolor=COLOR_BORDER,
            lightcolor=COLOR_BORDER,
            darkcolor=COLOR_BORDER,
        )
        self._spinbox_buttons = configure_spinbox_style(style, self)
        style.configure(
            "TCombobox",
            padding=7,
            fieldbackground="#FFFFFF",
            background="#FFFFFF",
            bordercolor=COLOR_BORDER,
            arrowcolor=COLOR_GREEN_DARK,
        )
        style.map("TCombobox", fieldbackground=[("readonly", "#FFFFFF")])
        self._output_choice_arrow = configure_output_choice_style(style, self)
        style.configure("TNotebook", background=COLOR_CARD, borderwidth=0, tabmargins=(0, 6, 0, 0))
        style.configure(
            "TNotebook.Tab",
            padding=(18, 9),
            background="#EEF3EF",
            foreground=COLOR_MUTED,
            borderwidth=0,
            font=("Segoe UI Semibold", 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", COLOR_GREEN_SOFT), ("active", "#EAF1EB")],
            foreground=[("selected", COLOR_GREEN_DARK)],
        )
        style.configure(
            "Treeview",
            background="#FFFFFF",
            fieldbackground="#FFFFFF",
            foreground=COLOR_INK,
            rowheight=30,
            bordercolor=COLOR_BORDER,
        )
        style.configure(
            "Treeview.Heading",
            background=COLOR_GREEN_SOFT,
            foreground=COLOR_GREEN_DARK,
            relief="flat",
            borderwidth=0,
            lightcolor=COLOR_GREEN_SOFT,
            darkcolor=COLOR_GREEN_SOFT,
            font=("Segoe UI Semibold", 9),
            padding=6,
        )
        style.configure(
            "TScrollbar",
            background="#BECFC3",
            troughcolor=COLOR_BG,
            arrowcolor=COLOR_GREEN_DARK,
            bordercolor=COLOR_BORDER,
            lightcolor=COLOR_BORDER,
            darkcolor=COLOR_BORDER,
            gripcount=0,
        )
        style.map("TScrollbar", background=[("pressed", "#A3B9AA"), ("active", "#AFC3B5")])
        style.map("Treeview", background=[("selected", "#D8E9DC")], foreground=[("selected", COLOR_INK)])

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=UI_WINDOW_INSET, style="App.TFrame")
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=0)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(1, weight=1)

        header = ttk.Frame(outer, style="App.TFrame")
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, UI_CONTROL_GAP))
        ttk.Label(header, image=self.header_icon, style="App.TLabel").pack(side="left", padx=(0, UI_SECTION_GAP))
        heading = ttk.Frame(header, style="App.TFrame")
        heading.pack(side="left", fill="x", expand=True)
        ttk.Label(heading, text=APP_NAME, style="AppTitle.TLabel").pack(anchor="w")
        ttk.Label(
            heading,
            text="Create, import and print durable greenhouse plant labels.",
            style="AppSubtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        ttk.Label(
            header,
            text=f"Version {APP_VERSION}",
            style="AppSubtitle.TLabel",
        ).pack(side="right", anchor="n", padx=(12, 0), pady=(6, 0))

        form = ttk.Frame(outer, width=550, style="App.TFrame")
        form.grid(row=1, column=0, sticky="nsew", padx=(0, UI_SECTION_GAP))
        form.grid_propagate(False)
        form.columnconfigure(0, weight=1)
        form.rowconfigure(0, weight=1)

        self.source_card_shell = RoundedCard(form, height=230)
        self.source_card_shell.grid(row=0, column=0, sticky="nsew")
        source_card = self.source_card_shell.content
        source_card.columnconfigure(0, weight=1)
        source_card.rowconfigure(2, weight=1)
        ttk.Label(source_card, text="Prepare labels", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        RoundedButton(
            source_card, text="Import CSV…", command=self.load_csv, width=122,
        ).grid(row=0, column=1, sticky="e")
        self.label_type_switch = SegmentedControl(
            source_card,
            [("Plant tags", PLANT_TAGS), ("Bucket tags", BUCKET_TAGS)],
            self.select_label_type,
        )
        self.label_type_switch.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(UI_CONTROL_GAP, UI_TIGHT_GAP))
        source_content = ttk.Frame(source_card, style="Card.TFrame")
        source_content.grid(row=2, column=0, columnspan=2, sticky="nsew")
        source_content.columnconfigure(0, weight=1)
        source_content.rowconfigure(0, weight=1)

        self.generate_tab = ttk.Frame(source_content, padding=UI_CONTROL_GAP, style="Pane.TFrame")
        self.csv_tab = ttk.Frame(source_content, padding=UI_CONTROL_GAP, style="Pane.TFrame")
        self.bucket_tab = ttk.Frame(source_content, padding=UI_CONTROL_GAP, style="Pane.TFrame")
        self.generate_tab.grid(row=0, column=0, sticky="nsew")

        self.generate_tab.columnconfigure(0, weight=1)
        self.generate_tab.rowconfigure(2, weight=1)
        sequence_header = ttk.Frame(self.generate_tab, style="Card.TFrame")
        sequence_header.grid(row=0, column=0, sticky="ew")
        ttk.Label(sequence_header, text="Create sequence", style="TabTitle.TLabel").pack(side="left")
        self.resume_csv_button = RoundedButton(
            sequence_header, text="Use imported tags", command=lambda: self.select_plant_source("csv"),
            width=136, height=UI_COMPACT_BUTTON_HEIGHT,
        )
        sequence_description = ttk.Label(
            self.generate_tab,
            text=(
                "Tag IDs follow SF-PLANT-[batch code]-[three-digit plant number]. "
                "Batch codes are converted to uppercase; starting plant number and quantity must be 1–999."
            ),
            style="Muted.TLabel",
            wraplength=480,
        )
        sequence_description.grid(row=1, column=0, sticky="w", pady=(2, 10))
        self.generate_tab.bind(
            "<Configure>",
            lambda event: sequence_description.configure(wraplength=max(1, event.width - 16)),
        )

        rows_area = ttk.Frame(self.generate_tab, style="Card.TFrame")
        rows_area.grid(row=2, column=0, sticky="nsew")
        rows_area.columnconfigure(0, weight=1)
        rows_area.rowconfigure(0, weight=1)
        self.rows_canvas = tk.Canvas(rows_area, height=105, background=COLOR_CARD, highlightthickness=0)
        self.rows_scroll = ttk.Scrollbar(rows_area, orient="vertical", command=self.rows_canvas.yview)
        self.rows_canvas.configure(yscrollcommand=self.rows_scroll.set)
        self.rows_canvas.grid(row=0, column=0, sticky="nsew")
        self.rows_scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))

        self.rows_inner = ttk.Frame(self.rows_canvas, style="Card.TFrame")
        self.rows_window = self.rows_canvas.create_window((0, 0), window=self.rows_inner, anchor="nw")
        self.rows_inner.columnconfigure(0, weight=1)
        self.rows_inner.bind("<Configure>", self._update_rows_scrollregion)
        self.rows_canvas.bind("<Configure>", self._resize_rows_inner)
        self.rows_canvas.bind("<MouseWheel>", self._scroll_rows)

        columns = ttk.Frame(self.rows_inner, style="Card.TFrame")
        columns.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        columns.columnconfigure(0, minsize=34)
        columns.columnconfigure(1, weight=1, uniform="sequence_text")
        columns.columnconfigure(2, weight=1, uniform="sequence_text")
        columns.columnconfigure(3, minsize=76)
        columns.columnconfigure(4, minsize=80)
        ttk.Label(columns, text="#", style="Column.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(columns, text="Batch code", style="Column.TLabel").grid(
            row=0, column=1, sticky="w", padx=(UI_CONTROL_GAP, 0)
        )
        ttk.Label(columns, text="Cultivar name", style="Column.TLabel").grid(
            row=0, column=2, sticky="w", padx=(UI_CONTROL_GAP, 0)
        )
        ttk.Label(columns, text="First plant number", style="Column.TLabel").grid(
            row=0, column=3, sticky="w", padx=(UI_CONTROL_GAP, 0)
        )
        ttk.Label(columns, text="Quantity", style="Column.TLabel").grid(
            row=0, column=4, sticky="w", padx=(UI_CONTROL_GAP, 0)
        )
        self._bind_rows_mousewheel(columns)

        ttk.Label(
            self.bucket_tab, text=BUCKET_SETUP_PENDING, style="Muted.TLabel", wraplength=440,
        ).grid(row=0, column=0, sticky="w")

        self.csv_tab.columnconfigure(0, weight=1)
        ttk.Label(
            self.csv_tab,
            text="Imported plant tags",
            style="TabTitle.TLabel",
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))
        csv_actions = ttk.Frame(self.csv_tab, style="Card.TFrame")
        csv_actions.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        RoundedButton(
            csv_actions,
            text="Use sequence",
            command=lambda: self.select_plant_source("sequence"),
            width=112,
        ).grid(row=0, column=0, sticky="w")
        RoundedButton(
            csv_actions,
            text="Clear import",
            command=self.clear_csv,
            width=96,
            kind="secondary",
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        RoundedButton(
            csv_actions,
            text="Preview imported tags",
            command=self.show_csv_preview,
            width=154,
            kind="secondary",
        ).grid(row=0, column=2, sticky="w", padx=(8, 0))
        ttk.Label(self.csv_tab, textvariable=self.csv_file_var, style="Muted.TLabel", wraplength=450).grid(
            row=2, column=0, sticky="w", pady=(2, 4)
        )
        ttk.Label(self.csv_tab, textvariable=self.csv_summary_var, style="Status.TLabel", wraplength=450).grid(
            row=3, column=0, sticky="w"
        )

        self.preview_card_shell = RoundedCard(outer, height=500)
        self.preview_card_shell.grid(row=1, column=1, sticky="nsew")
        preview_frame = self.preview_card_shell.content
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(2, weight=1)
        ttk.Label(preview_frame, text="Label preview", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        self.preview_description = ttk.Label(
            preview_frame,
            style="Muted.TLabel",
            wraplength=410,
        )
        self.preview_description.grid(row=1, column=0, sticky="w", pady=(2, 8))
        preview_frame.bind(
            "<Configure>",
            lambda event: self.preview_description.configure(wraplength=max(1, event.width - 28)),
        )
        preview_well = RoundedPanel(preview_frame, fill=COLOR_PREVIEW, outline=COLOR_BORDER)
        preview_well.grid(row=2, column=0, sticky="nsew")
        preview_well.content.columnconfigure(0, weight=1)
        preview_well.content.rowconfigure(0, weight=1)
        self.preview_canvas = tk.Canvas(preview_well.content, background=COLOR_PREVIEW, highlightthickness=0)
        preview_scroll = ttk.Scrollbar(preview_well.content, orient="vertical", command=self.preview_canvas.yview)
        self.preview_canvas.configure(yscrollcommand=preview_scroll.set)
        self.preview_canvas.grid(row=0, column=0, sticky="nsew")
        preview_scroll.grid(row=0, column=1, sticky="ns", padx=(UI_CONTROL_GAP, 0))
        self.preview_canvas.bind("<Configure>", self.draw_preview)
        self.preview_canvas.bind(
            "<MouseWheel>",
            lambda event: self.preview_canvas.yview_scroll(int(-event.delta / 120), "units"),
        )

        self.output_footer_shell = RoundedPanel(preview_frame, height=112)
        self.output_footer_shell.grid(row=3, column=0, sticky="ew", pady=(UI_SECTION_GAP, 0))
        footer = self.output_footer_shell.content
        footer.columnconfigure(0, weight=1)
        footer.rowconfigure(0, weight=0)

        destination_line = ttk.Frame(footer, style="Footer.TFrame")
        destination_line.grid(row=0, column=0, sticky="ew")
        destination_line.columnconfigure(0, weight=1)
        self.output_destination_label = ttk.Label(
            destination_line,
            textvariable=self.output_destination_var,
            style="FooterTitle.TLabel",
            wraplength=230,
        )
        self.output_destination_label.grid(row=0, column=0, sticky="ew", padx=(0, UI_CONTROL_GAP))
        destination_line.bind(
            "<Configure>",
            lambda event: self.output_destination_label.configure(wraplength=max(1, event.width - 132)),
        )
        self.output_settings_button = RoundedButton(
            destination_line,
            text="Output settings…",
            command=self.open_output_settings,
            width=126,
            height=UI_COMPACT_BUTTON_HEIGHT,
            kind="secondary",
            canvas_bg=COLOR_GREEN_SOFT,
        )
        self.output_settings_button.grid(row=0, column=1, sticky="e")

        self.printer_status_label = ttk.Label(
            footer,
            textvariable=self.printer_status_var,
            style="FooterStatus.TLabel",
        )
        self.printer_status_label.grid(row=1, column=0, sticky="w", pady=(2, 0))

        self.output_button = RoundedButton(
            footer,
            text="Print labels",
            command=self.run_output,
            width=150,
            kind="primary",
            canvas_bg=COLOR_GREEN_SOFT,
        )
        self.output_button.grid(row=2, column=0, sticky="ew", pady=(UI_CONTROL_GAP, 0))
        self.output_button.grid_remove()

        self.output_hint_label = ttk.Label(
            footer,
            textvariable=self.output_hint_var,
            style="FooterMuted.TLabel",
            wraplength=260,
        )
        self.output_hint_label.grid(row=2, column=0, sticky="ew", pady=(UI_CONTROL_GAP, 0))
        footer.bind("<Configure>", self._resize_output_footer)

        self.output_status_label = ttk.Label(
            footer,
            textvariable=self.status_var,
            style="FooterMuted.TLabel",
            wraplength=260,
        )
        self.output_status_label.grid(row=3, column=0, sticky="ew", pady=(UI_TIGHT_GAP, 0))
        self.output_status_label.grid_remove()

        self.output_progress_panel = tk.Frame(footer, background=COLOR_GREEN_SOFT)
        self.output_progress_panel.columnconfigure(0, weight=1)
        progress_line = tk.Frame(self.output_progress_panel, background=COLOR_GREEN_SOFT)
        progress_line.grid(row=0, column=0, sticky="ew")
        progress_line.columnconfigure(0, weight=1)
        tk.Label(
            progress_line,
            textvariable=self.progress_var,
            background=COLOR_GREEN_SOFT,
            foreground=COLOR_INK,
            font=("Segoe UI Semibold", 9),
        ).grid(row=0, column=0, sticky="w")
        self.cancel_button = RoundedButton(
            progress_line,
            text="Stop",
            command=self.cancel_print,
            width=62,
            height=UI_COMPACT_BUTTON_HEIGHT,
            kind="danger",
            canvas_bg=COLOR_GREEN_SOFT,
        )
        self.cancel_button.configure(state="disabled")
        self.cancel_button.grid(row=0, column=1, sticky="e")
        self.progress = RoundedProgress(self.output_progress_panel)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(2, 2))
        tk.Label(
            self.output_progress_panel,
            textvariable=self.status_var,
            background=COLOR_GREEN_SOFT,
            foreground=COLOR_GREEN_DARK,
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(row=2, column=0, sticky="ew")
        self.output_progress_panel.grid(row=2, column=0, sticky="ew", pady=(UI_CONTROL_GAP, 0))
        self.output_progress_panel.grid_remove()

    def _resize_output_footer(self, event) -> None:
        wraplength = max(1, event.width - 8)
        self.output_hint_label.configure(wraplength=wraplength)
        self.output_status_label.configure(wraplength=wraplength)

    def select_label_type(self, label_type: str) -> None:
        self.label_type_switch.set(label_type)
        self.label_type = label_type
        self.show_label_workspace()

    def select_plant_source(self, source: str) -> None:
        self.plant_source = source
        self.show_label_workspace()

    def show_label_workspace(self) -> None:
        for tab in (self.generate_tab, self.csv_tab, self.bucket_tab):
            tab.grid_remove()
        if self.csv_records:
            self.resume_csv_button.pack(side="right")
        else:
            self.resume_csv_button.pack_forget()
        if self.label_type == BUCKET_TAGS:
            tab = self.bucket_tab
        else:
            tab = self.csv_tab if self.plant_source == "csv" else self.generate_tab
        tab.grid(row=0, column=0, sticky="nsew")
        self.on_destination_changed()
        if self.preview_after_id is not None:
            self.after_cancel(self.preview_after_id)
        self.preview(quiet=True)
        self.preview_canvas.yview_moveto(0)

    def _update_rows_scrollregion(self, _event=None) -> None:
        self.rows_canvas.configure(scrollregion=self.rows_canvas.bbox("all"))
        self.after_idle(self._sync_rows_scrollbar)

    def _resize_rows_inner(self, event) -> None:
        self.rows_canvas.itemconfigure(self.rows_window, width=event.width)
        self.after_idle(self._sync_rows_scrollbar)

    def _rows_need_scroll(self) -> bool:
        bounds = self.rows_canvas.bbox("all")
        if bounds is None:
            return False
        content_height = bounds[3] - bounds[1]
        return content_height > self.rows_canvas.winfo_height() + 1

    def _sync_rows_scrollbar(self) -> None:
        if self._rows_need_scroll():
            self.rows_scroll.grid()
        else:
            self.rows_scroll.grid_remove()
            self.rows_canvas.yview_moveto(0.0)

    def _scroll_rows(self, event) -> str:
        if self._rows_need_scroll():
            self.rows_canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _bind_rows_mousewheel(self, widget: tk.Misc) -> None:
        """Make the sequence list scroll while the pointer is over any row control."""
        widget.bind("<MouseWheel>", self._scroll_rows)
        for child in widget.winfo_children():
            self._bind_rows_mousewheel(child)

    def _show_last_input_row(self) -> None:
        self._sync_rows_scrollbar()
        if self._rows_need_scroll():
            self.rows_canvas.yview_moveto(1.0)
        else:
            self.rows_canvas.yview_moveto(0.0)

    def add_input_row(self) -> None:
        batch_code_var = tk.StringVar()
        cultivar_var = tk.StringVar()
        start_var = tk.StringVar(value="1")
        quantity_var = tk.StringVar(value="1")
        frame = ttk.Frame(self.rows_inner, style="Card.TFrame")
        frame.grid(row=len(self.input_rows) + 1, column=0, sticky="ew", pady=UI_TIGHT_GAP)
        frame.columnconfigure(0, minsize=34)
        frame.columnconfigure(1, weight=1, uniform="sequence_text")
        frame.columnconfigure(2, weight=1, uniform="sequence_text")
        frame.columnconfigure(3, minsize=76)
        frame.columnconfigure(4, minsize=80)
        number_label = ttk.Label(
            frame,
            text=str(len(self.input_rows) + 1),
            style="Card.TLabel",
        )
        number_label.grid(row=0, column=0, sticky="w")
        RoundedField(frame, textvariable=batch_code_var).grid(
            row=0, column=1, sticky="ew", padx=(UI_CONTROL_GAP, 0)
        )
        RoundedField(frame, textvariable=cultivar_var).grid(
            row=0, column=2, sticky="ew", padx=(UI_CONTROL_GAP, 0)
        )
        RoundedField(frame, textvariable=start_var, width=66, kind="number").grid(
            row=0, column=3, sticky="ew", padx=(UI_CONTROL_GAP, 0)
        )
        RoundedField(frame, textvariable=quantity_var, width=70, kind="number").grid(
            row=0, column=4, sticky="ew", padx=(UI_CONTROL_GAP, 0)
        )
        self._bind_rows_mousewheel(frame)
        row = InputRow(frame, number_label, batch_code_var, cultivar_var, start_var, quantity_var)
        self.input_rows.append(row)
        batch_code_var.trace_add("write", self.on_inputs_changed)
        cultivar_var.trace_add("write", self.on_inputs_changed)
        start_var.trace_add("write", self.schedule_preview)
        quantity_var.trace_add("write", self.schedule_preview)
        self.after_idle(self._show_last_input_row)

    @staticmethod
    def row_has_content(row: InputRow) -> bool:
        return bool(row.batch_code_var.get().strip() or row.cultivar_var.get().strip())

    def on_inputs_changed(self, *_args) -> None:
        if not self.adjusting_rows:
            self.adjusting_rows = True
            try:
                while len(self.input_rows) > 1 and not self.row_has_content(self.input_rows[-1]) and not self.row_has_content(self.input_rows[-2]):
                    removed = self.input_rows.pop()
                    removed.frame.destroy()
                if self.row_has_content(self.input_rows[-1]):
                    self.add_input_row()
                for index, row in enumerate(self.input_rows, 1):
                    row.number_label.configure(text=str(index))
            finally:
                self.adjusting_rows = False
        self.schedule_preview()

    def custom_tags(self, require_complete: bool) -> list[Tag]:
        tags: list[Tag] = []
        seen: dict[str, int] = {}
        for index, row in enumerate(self.input_rows, 1):
            batch_code = row.batch_code_var.get().strip().upper()
            cultivar = row.cultivar_var.get().strip()
            if not batch_code and not cultivar:
                continue
            if not batch_code:
                raise ValueError(f"Entry {index}: enter a batch code.")
            if require_complete and not cultivar:
                raise ValueError(f"Entry {index}: enter a cultivar.")

            invalid_batch = sorted(set(batch_code) - set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-"))
            if invalid_batch:
                shown = " ".join(repr(ch) for ch in invalid_batch)
                raise ValueError(f"Entry {index}: unsupported batch-code character(s): {shown}")

            start_text = row.start_var.get().strip()
            quantity_text = row.quantity_var.get().strip()
            if not start_text and not require_complete:
                start = 1
            else:
                try:
                    start = int(start_text)
                except ValueError as exc:
                    raise ValueError(f"Entry {index}: start number must be a whole number.") from exc
            if not quantity_text and not require_complete:
                quantity = 1
            else:
                try:
                    quantity = int(quantity_text)
                except ValueError as exc:
                    raise ValueError(f"Entry {index}: quantity must be a whole number.") from exc
            if not 1 <= start <= 999:
                raise ValueError(f"Entry {index}: start number must be between 1 and 999.")
            if not 1 <= quantity <= 999:
                raise ValueError(f"Entry {index}: quantity must be between 1 and 999.")
            if start + quantity - 1 > 999:
                raise ValueError(f"Entry {index}: the sequence would exceed plant number 999.")

            for plant_number in range(start, start + quantity):
                tag_id = f"SF-PLANT-{batch_code}-{plant_number:03d}"
                validate_tag_for_batch(tag_id, batch_code, f"Entry {index}")
                if tag_id in seen:
                    raise ValueError(f"Entry {index}: {tag_id} duplicates entry {seen[tag_id]}.")
                seen[tag_id] = index
                tags.append(Tag(tag_id, cultivar))
        return tags

    def active_tags(self, require_data: bool, require_complete: bool) -> list[Tag]:
        if self.label_type != PLANT_TAGS:
            raise ValueError(BUCKET_SETUP_PENDING)
        if self.plant_source == "csv":
            tags = [record.tag for record in self.csv_records]
            if require_data and not tags:
                raise ValueError("Load a farm-app CSV file first.")
            return tags
        tags = self.custom_tags(require_complete)
        if require_data and not tags:
            raise ValueError("Enter at least one batch code, cultivar, start number and quantity.")
        return tags

    def layout_rows(self, require_data: bool, require_complete: bool) -> list[list[Tag]]:
        tags = self.active_tags(require_data, require_complete)
        return [tags[index : index + 4] for index in range(0, len(tags), 4)]

    def load_csv(self) -> None:
        folder = self.last_import_folder
        if folder is None or not folder.is_dir():
            folder = downloads_folder()
        selected = filedialog.askopenfilename(
            parent=self,
            title="Import farm-app labels",
            initialdir=str(folder),
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*")),
        )
        if not selected:
            return
        csv_path = Path(selected)
        self.last_import_folder = csv_path.parent
        remember_import_folder(csv_path.parent)
        try:
            label_type, records = read_label_csv(csv_path)
            # Only plant tag rows have a review and output workflow today.
            if label_type != PLANT_TAGS:
                raise ValueError(BUCKET_SETUP_PENDING)
            self.show_csv_preview(
                records=records,
                file_name=csv_path.name,
                confirm_import=True,
            )
        except Exception as exc:
            messagebox.showerror("Cannot load CSV", str(exc))

    def clear_csv(self) -> None:
        self._close_csv_preview()
        self.csv_records = []
        self.csv_file_var.set("")
        self.csv_summary_var.set("")
        self.select_plant_source("sequence")

    def _close_csv_preview(self) -> None:
        existing = getattr(self, "csv_preview_window", None)
        if existing is not None and existing.winfo_exists():
            try:
                existing.grab_release()
            except tk.TclError:
                pass
            existing.destroy()
        self.csv_preview_window = None

    def _confirm_csv_import(self, records: list[CsvRecord], file_name: str) -> None:
        self._close_csv_preview()
        self.csv_records = list(records)
        self.csv_file_var.set(file_name)
        counts = Counter(record.batch_code for record in records)
        batches = list(counts.items())
        details = " • ".join(f"{batch}: {count}" for batch, count in batches[:4])
        if len(batches) > 4:
            details += f" • +{len(batches) - 4} more"
        self.csv_summary_var.set(
            f"{count_phrase(len(records), 'plant tag', 'plant tags')} • "
            f"{count_phrase(len(counts), 'batch', 'batches')} • {details}"
        )
        self.plant_source = "csv"
        self.select_label_type(PLANT_TAGS)

    def show_csv_preview(
        self,
        *,
        records: list[CsvRecord] | None = None,
        file_name: str | None = None,
        confirm_import: bool = False,
    ) -> None:
        preview_records = list(self.csv_records if records is None else records)
        preview_file = self.csv_file_var.get() if file_name is None else file_name
        if not preview_records:
            messagebox.showinfo("CSV preview", "Choose a farm-app CSV file first.")
            return

        self._close_csv_preview()

        window = tk.Toplevel(self)
        self.csv_preview_window = window
        window.title("Review CSV import" if confirm_import else "Imported plant rows")
        window.configure(background=COLOR_BG)
        window.transient(self)
        window.bind("<Button-1>", self._clear_focus_on_background, add="+")
        window.protocol("WM_DELETE_WINDOW", self._close_csv_preview)
        preview_width = min(900, max(620, round(self.winfo_screenwidth() * 0.65)))
        preview_height = min(520, max(340, round(self.winfo_screenheight() * 0.55)))
        preview_x = self.winfo_rootx() + max(0, (self.winfo_width() - preview_width) // 2)
        preview_y = self.winfo_rooty() + max(0, (self.winfo_height() - preview_height) // 2)
        window.geometry(f"{preview_width}x{preview_height}+{preview_x}+{preview_y}")
        window.minsize(520, 280)

        shell = RoundedCard(window, height=preview_height - 28)
        shell.pack(fill="both", expand=True, padx=UI_WINDOW_INSET, pady=UI_WINDOW_INSET)
        content = shell.content
        content.columnconfigure(0, weight=1)
        content.rowconfigure(2, weight=1)
        ttk.Label(
            content,
            text="Review rows before importing" if confirm_import else "Imported plant rows",
            style="Section.TLabel",
        ).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            content,
            text=f"Plant tags • {len(preview_records)} rows • {preview_file}",
            wraplength=470,
            style="Muted.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 10))

        table_well = RoundedPanel(content, fill=COLOR_CARD, outline=COLOR_BORDER)
        table_well.grid(row=2, column=0, sticky="nsew")
        table_area = table_well.content
        table_area.columnconfigure(0, weight=1)
        table_area.rowconfigure(0, weight=1)
        tree = ttk.Treeview(
            table_area,
            columns=("tag", "cultivar", "batch"),
            show="headings",
            selectmode="browse",
        )
        tree.heading("tag", text="Tag ID")
        tree.heading("cultivar", text="Cultivar")
        tree.heading("batch", text="Batch code")
        tree.column("tag", width=330, minwidth=260, stretch=False)
        tree.column("cultivar", width=240, minwidth=180, stretch=False)
        tree.column("batch", width=240, minwidth=180, stretch=False)
        vertical = ttk.Scrollbar(table_area, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(table_area, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        for record in preview_records:
            tree.insert("", "end", values=(record.tag.tag_id, record.tag.cultivar, record.batch_code))

        controls = ttk.Frame(content, style="Card.TFrame")
        controls.grid(row=3, column=0, sticky="e", pady=(10, 0))
        RoundedButton(
            controls,
            text="Cancel" if confirm_import else "Close",
            command=self._close_csv_preview,
            width=92,
            kind="secondary",
        ).pack(side="left")
        if confirm_import:
            RoundedButton(
                controls,
                text="Confirm import",
                command=lambda: self._confirm_csv_import(preview_records, preview_file),
                width=142,
                kind="primary",
            ).pack(side="left", padx=(8, 0))
        window.grab_set()
        window.focus_force()

    def open_output_settings(self) -> None:
        if self.output_settings_window is not None and self.output_settings_window.winfo_exists():
            self.output_settings_window.lift()
            self.output_settings_window.focus_force()
            return

        window = self.output_settings_window = tk.Toplevel(self)
        window.title("Output settings")
        window.geometry("460x350")
        window.resizable(False, False)
        window.transient(self)
        window.configure(background=COLOR_BG)
        panel = RoundedCard(window, height=318)
        panel.pack(fill="both", expand=True, padx=UI_WINDOW_INSET, pady=UI_WINDOW_INSET)
        content = panel.content
        content.columnconfigure(0, weight=1)
        ttk.Label(content, text="Output settings", style="Section.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            content,
            text=f"{PRINT_COMPATIBILITY_NOTICE} Choose a compatible CAB printer or save a PRN file.",
            style="Muted.TLabel",
            wraplength=380,
        ).grid(row=1, column=0, sticky="w", pady=(2, UI_CONTROL_GAP))

        printer_line = ttk.Frame(content, style="Card.TFrame")
        printer_line.grid(row=2, column=0, sticky="ew")
        printer_line.columnconfigure(0, weight=1)
        printer_field = RoundedField(printer_line, textvariable=self.printer_var, kind="choice")
        printer_field.grid(row=0, column=0, sticky="ew")
        self.printer_combo = printer_field.field
        self.printer_combo.configure(values=tuple(self.printer_options))
        self.printer_combo.bind("<<ComboboxSelected>>", self.on_destination_changed)
        RoundedButton(
            printer_line,
            text="Refresh list",
            command=self.refresh_printers,
            width=116,
            kind="secondary",
        ).grid(row=0, column=1, padx=(UI_CONTROL_GAP, 0))

        settings_line = ttk.Frame(content, style="Card.TFrame")
        settings_line.grid(row=3, column=0, sticky="ew", pady=(UI_SECTION_GAP, 0))
        self.printer_settings_switch = ToggleSwitch(settings_line, self.use_printer_settings)
        self.printer_settings_switch.pack(side="left")
        ttk.Label(
            settings_line,
            text="Use printer settings for speed, darkness and tear-off",
            style="Card.TLabel",
            wraplength=330,
        ).pack(side="left", padx=(UI_CONTROL_GAP, 0))

        RoundedButton(
            content,
            text="Done",
            command=self._close_output_settings,
            width=92,
            kind="primary",
        ).grid(row=4, column=0, sticky="e", pady=(UI_SECTION_GAP, 0))
        window.protocol("WM_DELETE_WINDOW", self._close_output_settings)
        window.bind("<Escape>", lambda _event: self._close_output_settings())
        window.bind("<Return>", lambda _event: self._close_output_settings())
        window.grab_set()
        window.focus_force()

    def _close_output_settings(self) -> None:
        window = self.output_settings_window
        if window is None:
            return
        self.output_settings_window = None
        self.printer_combo = None
        window.grab_release()
        window.destroy()

    def refresh_printers(self, *, show_errors: bool = True) -> None:
        try:
            printers = WindowsPrinter.list_compatible()
            destinations = [*printers, SAVE_DESTINATION]
            self.printer_options = destinations
            if self.printer_combo is not None and self.printer_combo.winfo_exists():
                self.printer_combo.configure(values=tuple(destinations))
            if self.printer_var.get() not in destinations:
                self.printer_var.set(printers[0] if printers else SAVE_DESTINATION)
            self.on_destination_changed()
        except Exception as exc:
            self.printer_options = [SAVE_DESTINATION]
            if self.printer_combo is not None and self.printer_combo.winfo_exists():
                self.printer_combo.configure(values=(SAVE_DESTINATION,))
            self.printer_var.set(SAVE_DESTINATION)
            self.on_destination_changed()
            if show_errors:
                messagebox.showerror("Printer list", str(exc))

    def poll_printers(self) -> None:
        self.printer_poll_after_id = None
        if not self.winfo_exists():
            return
        self.refresh_printers(show_errors=False)
        self.printer_poll_after_id = self.after(2500, self.poll_printers)

    def on_destination_changed(self, _event=None) -> None:
        destination = self.printer_var.get().strip()
        ready = False
        if destination == SAVE_DESTINATION:
            self.output_destination_var.set("Save as PRN print file")
            self.printer_status_var.set("PRN file • no printer required")
            self.printer_status_label.configure(style="FooterStatus.TLabel")
            ready = True
        elif WindowsPrinter.is_compatible_name(destination):
            self.output_destination_var.set(destination)
            if WindowsPrinter.is_connected(destination):
                queued_jobs = WindowsPrinter.details(destination).jobs
                if queued_jobs:
                    noun = "job" if queued_jobs == 1 else "jobs"
                    self.printer_status_var.set(f"Attention • {queued_jobs} queued {noun}")
                    self.printer_status_label.configure(style="FooterWarning.TLabel")
                else:
                    self.printer_status_var.set("Connected • CAB MACH1/300")
                    self.printer_status_label.configure(style="FooterStatus.TLabel")
                    ready = True
            else:
                self.printer_status_var.set("Printer disconnected")
                self.printer_status_label.configure(style="FooterWarning.TLabel")
        else:
            self.output_destination_var.set("No compatible output selected")
            self.printer_status_var.set("Printer disconnected")
            self.printer_status_label.configure(style="FooterWarning.TLabel")
        self.destination_ready = ready
        self.update_output_controls()

    def update_output_controls(self) -> None:
        printing = self.print_thread is not None
        ready = self.job_ready and self.label_type == PLANT_TAGS
        if printing:
            self.output_button.grid_remove()
            self.output_hint_label.grid_remove()
            self.output_status_label.grid_remove()
            self.output_progress_panel.grid()
            self.output_settings_button.configure(state="disabled")
            self.output_footer_shell.configure(height=152)
        else:
            self.output_progress_panel.grid_remove()
            self.output_settings_button.configure(state="normal")
            self.output_footer_shell.configure(height=144 if ready else 102)
            self.output_button.configure(
                text="Save print file…" if self.printer_var.get().strip() == SAVE_DESTINATION else "Print labels",
                state="normal" if ready and self.destination_ready else "disabled",
            )
            if ready:
                self.output_button.grid()
                self.output_hint_label.grid_remove()
                self.output_status_label.grid()
            else:
                self.output_button.grid_remove()
                self.output_status_label.grid_remove()
                self.output_hint_var.set(
                    BUCKET_SETUP_PENDING
                    if self.label_type == BUCKET_TAGS
                    else "Complete label preparation to enable output."
                )
                self.output_hint_label.grid()

    def schedule_preview(self, *_args) -> None:
        if self.preview_after_id is not None:
            self.after_cancel(self.preview_after_id)
        self.preview_after_id = self.after(300, lambda: self.preview(quiet=True))

    @staticmethod
    def preview_key(row: list[Tag]) -> tuple[tuple[str, str], ...]:
        return tuple((tag.tag_id, tag.cultivar) for tag in row)

    def preview(self, quiet: bool = False) -> None:
        self.preview_after_id = None
        self.job_ready = False
        if self.label_type == BUCKET_TAGS:
            self.preview_description.configure(text=BUCKET_SETUP_PENDING)
            self.preview_sources = []
            self.preview_total_rows = 0
            self.draw_preview()
            if self.print_thread is None:
                self.status_var.set("Bucket tag output is pending.")
            self.update_output_controls()
            return
        self.preview_description.configure(text="Each row holds four tags. Layout guides appear in the preview only.")
        try:
            ready = False
            try:
                rows = self.layout_rows(require_data=False, require_complete=True)
                ready = bool(rows)
            except ValueError as exc:
                self.preview_description.configure(text=str(exc))
                rows = self.layout_rows(require_data=False, require_complete=False)
            if not rows:
                rows = [[]]
            self.preview_total_rows = len(rows) if any(rows) else 0
            visible_rows = rows[:MAX_PREVIEW_ROWS]
            cache: dict[tuple[tuple[str, str], ...], Image.Image] = {}
            sources: list[Image.Image] = []
            for row in visible_rows:
                key = self.preview_key(row)
                if key not in cache:
                    image = make_preview(render_tags(row), placeholder_from=len(row))
                    image = image.resize((PREVIEW_WIDTH, PREVIEW_HEIGHT), Image.Resampling.LANCZOS)
                    cache[key] = image
                sources.append(cache[key])
            self.preview_sources = sources
            self.draw_preview()
            self.job_ready = ready
            tag_count = sum(len(row) for row in rows if row)
            printed_rows = 0 if tag_count == 0 else len(rows)
            suffix = ""
            if printed_rows > MAX_PREVIEW_ROWS:
                suffix = f" Preview shows the first {MAX_PREVIEW_ROWS} rows."
            if self.print_thread is None:
                self.status_var.set(
                    f"Layout: {count_phrase(tag_count, 'tag', 'tags')} across "
                    f"{count_phrase(printed_rows, 'physical row', 'physical rows')}.{suffix}"
                )
        except Exception as exc:
            self.preview_sources = []
            self.preview_total_rows = 0
            self.draw_preview()
            self.preview_description.configure(text=str(exc))
            if not quiet:
                messagebox.showerror("Cannot preview", str(exc))
        finally:
            self.update_output_controls()

    def draw_preview(self, _event=None) -> None:
        self.preview_canvas.delete("all")
        self.preview_photos = []
        if not self.preview_sources:
            self.preview_canvas.configure(scrollregion=(0, 0, 0, 0))
            return
        canvas_width = self.preview_canvas.winfo_width()
        if canvas_width < 80:
            return
        display_width = min(PREVIEW_WIDTH, max(1, canvas_width - 28))
        display_height = round(display_width * TAG_HEIGHT_MM / PHYSICAL_WIDTH_MM)
        photo_cache: dict[tuple[int, int], ImageTk.PhotoImage] = {}
        gap = 44
        left = max(14, (canvas_width - display_width) // 2)
        y = 30
        total = self.preview_total_rows
        for index, source in enumerate(self.preview_sources, 1):
            cache_key = (id(source), display_width)
            if cache_key not in photo_cache:
                display_image = source
                if source.width != display_width:
                    display_image = source.resize(
                        (display_width, display_height),
                        Image.Resampling.LANCZOS,
                    )
                photo_cache[cache_key] = ImageTk.PhotoImage(display_image)
            photo = photo_cache[cache_key]
            self.preview_photos.append(photo)
            self.preview_canvas.create_text(
                left,
                y - 8,
                text=f"Physical row {index} of {total}" if total else "Preview",
                anchor="sw",
                fill="#333333",
                font=("Segoe UI Semibold", 10),
            )
            self.preview_canvas.create_rectangle(
                left - 1,
                y - 1,
                left + display_width,
                y + display_height,
                outline=COLOR_BORDER,
            )
            self.preview_canvas.create_image(left, y, image=photo, anchor="nw")
            y += display_height + gap
        self.preview_canvas.configure(scrollregion=(0, 0, canvas_width, y))

    @staticmethod
    def build_batch_prn(rows: list[list[Tag]], *, use_printer_settings: bool = False) -> bytes:
        cache: dict[tuple[tuple[str, str], ...], bytes] = {}
        jobs: list[bytes] = []
        for row in rows:
            key = PlantTagApp.preview_key(row)
            if key not in cache:
                cache[key] = build_prn(render_tags(row), use_printer_settings=use_printer_settings)
            jobs.append(cache[key])
        return b"".join(jobs)

    def run_output(self) -> None:
        if self.printer_var.get().strip() == SAVE_DESTINATION:
            self.save_prn()
        else:
            self.print_tags()

    def save_prn(self) -> None:
        try:
            rows = self.layout_rows(require_data=True, require_complete=True)
            data = self.build_batch_prn(rows, use_printer_settings=self.use_printer_settings.get())
            target = filedialog.asksaveasfilename(
                title="Save raw MACH1 print job",
                defaultextension=".prn",
                filetypes=(("Printer files", "*.prn"), ("All files", "*.*")),
                initialfile="MACH1-Plant-Tags.prn",
            )
            if target:
                Path(target).write_bytes(data)
                self.status_var.set(f"Saved {sum(len(row) for row in rows)} tags across {len(rows)} rows.")
        except Exception as exc:
            messagebox.showerror("Cannot save PRN", str(exc))

    def print_tags(self) -> None:
        try:
            if self.print_thread is not None:
                raise ValueError("A print run is already in progress.")
            printer = self.printer_var.get().strip()
            if not printer:
                raise ValueError("Connect the CAB MACH1/300 by USB, then refresh the printer list.")
            if not WindowsPrinter.is_compatible_name(printer):
                raise ValueError("Direct printing is restricted to a CAB MACH1/300 printer queue.")
            if not WindowsPrinter.is_connected(printer):
                raise ValueError("The selected CAB MACH1/300 is no longer available. Reconnect it and refresh.")
            queued_jobs = WindowsPrinter.details(printer).jobs
            if queued_jobs:
                raise ValueError(
                    f"Windows still has {queued_jobs} pending job(s) for this printer. "
                    "Review or clear its print queue before starting another run."
                )
            rows = self.layout_rows(require_data=True, require_complete=True)
            total_tags = sum(len(row) for row in rows)
            use_printer_settings = self.use_printer_settings.get()
            settings_source = "Printer’s current settings" if use_printer_settings else "Studio defaults"
            if not messagebox.askyesno(
                "Print plant tags",
                f"Print {count_phrase(total_tags, 'tag', 'tags')} across "
                f"{count_phrase(len(rows), 'physical row', 'physical rows')} on {printer}?\n\n"
                f"{settings_source} will control speed, darkness and tear-off.\n\n"
                f"{PRINT_COMPATIBILITY_NOTICE}\n\n"
                "Confirm the physical printer and loaded stock before continuing.",
            ):
                return
            self.cancel_event.clear()
            self.last_submitted_row = 0
            self.completed_tags = 0
            self.progress.set_progress(0, total_tags)
            self.progress_var.set(f"0/{total_tags} tags • row 0/{len(rows)}")
            self.output_button.configure(state="disabled")
            self.cancel_button.configure(state="normal")
            self.status_var.set(f"Printing on {printer}…")
            self.print_thread = threading.Thread(
                target=self.print_worker,
                args=(printer, rows, total_tags, use_printer_settings),
                daemon=True,
            )
            self.update_output_controls()
            try:
                self.print_thread.start()
            except Exception:
                self.print_thread = None
                self.cancel_button.configure(state="disabled")
                self.on_destination_changed()
                raise
        except Exception as exc:
            messagebox.showerror("Cannot print", str(exc))

    def print_worker(
        self, printer: str, rows: list[list[Tag]], total_tags: int, use_printer_settings: bool = False
    ) -> None:
        cache: dict[tuple[tuple[str, str], ...], bytes] = {}
        row_seconds = PRINTER_SETTINGS_ROW_SECONDS if use_printer_settings else ROW_PRINT_SECONDS
        try:
            for row_index, row in enumerate(rows, 1):
                if self.cancel_event.is_set():
                    break
                key = self.preview_key(row)
                if key not in cache:
                    cache[key] = build_prn(render_tags(row), use_printer_settings=use_printer_settings)
                WindowsPrinter.send_raw(printer, cache[key])
                self.last_submitted_row = row_index
                self.completed_tags += len(row)
                self.after(0, self.update_print_progress, self.completed_tags, total_tags, row_index, len(rows))
                if self.cancel_event.wait(row_seconds):
                    break
            cancelled = self.cancel_event.is_set() and self.completed_tags < total_tags
            self.after(0, self.finish_printing, cancelled, total_tags, len(rows), None)
        except Exception as exc:
            self.after(0, self.finish_printing, False, total_tags, len(rows), str(exc))

    def update_print_progress(self, completed: int, total: int, row: int, rows: int) -> None:
        self.progress.set_progress(completed, total)
        self.progress_var.set(f"{completed}/{total} tags • row {row}/{rows}")

    def cancel_print(self) -> None:
        if self.print_thread is not None and self.print_thread.is_alive():
            self.cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self.status_var.set("Stopping after the current physical row.")

    def finish_printing(self, cancelled: bool, total_tags: int, rows: int, error: str | None) -> None:
        self.print_thread = None
        self.on_destination_changed()
        self.cancel_button.configure(state="disabled")
        if error:
            self.status_var.set(f"Printing stopped: {error}")
            messagebox.showerror("Printing stopped", error)
        elif cancelled:
            self.status_var.set(f"Stopped at {self.completed_tags}/{total_tags} tags, row {self.last_submitted_row}/{rows}.")
        else:
            self.status_var.set(f"Completed {total_tags}/{total_tags} tags across {rows} rows.")

    def close_app(self) -> None:
        self.cancel_event.set()
        if self.printer_poll_after_id is not None:
            self.after_cancel(self.printer_poll_after_id)
        self.destroy()


def self_test(output: Path | None = None) -> None:
    sample = "SF-PLANT-PER-2026-W10-001-081"
    assert count_phrase(1, "batch", "batches") == "1 batch"
    assert count_phrase(2, "batch", "batches") == "2 batches"
    qr = qr_image(sample)
    assert qr.size == (QR_IMAGE_PIXELS, QR_IMAGE_PIXELS)
    assert QR_VERSION == 2
    assert QR_ERROR_LEVEL == "M"
    assert QR_MATRIX_MODULES == 25
    assert QR_MODULE_PIXELS == 9
    assert abs(qr.width / DOTS_PER_MM - 19.05) < 0.01
    image = render_tags([Tag(sample, "Permanent Marker")])
    slot_width = mm(TAG_WIDTH_MM)
    qr_left = mm(PHYSICAL_X_MM) + (slot_width - qr.width) // 2
    left_clearance = qr_left - mm(PHYSICAL_X_MM)
    right_clearance = mm(PHYSICAL_X_MM) + slot_width - (qr_left + qr.width)
    bottom_clearance = mm(TAG_HEIGHT_MM) - (mm(QR_TOP_MM) + qr.height)
    assert left_clearance >= mm(2.9)
    assert right_clearance >= mm(2.9)
    assert bottom_clearance >= mm(2.9)
    prn = build_prn(image)
    assert prn.startswith(b"^Q179,4,0-\n^W110")
    assert f"^S{PRINT_SPEED_IPS}\n".encode("ascii") in prn[:160]
    printer_settings_prn = build_prn(image, use_printer_settings=True)
    default_commands = f"^H10\n^S{PRINT_SPEED_IPS}\n^E13\n".encode("ascii")
    header_prefix = b"^Q179,4,0-\n^W110\n^AT\n"
    assert prn.startswith(header_prefix + default_commands)
    assert printer_settings_prn == header_prefix + prn[len(header_prefix + default_commands):]
    assert len(image.tobytes()) == BYTES_PER_ROW * RASTER_HEIGHT
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        qr.save(output / "plant-tag-qr.png")
        make_preview(image).save(output / "plant-tag-preview.png")
        (output / "MACH1-Plant-Tag-Test.prn").write_bytes(prn)
    print("Self-test passed")


def main() -> None:
    parser = argparse.ArgumentParser(description="CAB MACH1/300 four-across plant tag printer")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--sample-output", type=Path)
    args = parser.parse_args()
    if args.self_test or args.sample_output:
        self_test(args.sample_output)
        return
    if sys.platform != "win32":
        raise SystemExit("The printer chooser and RAW printing require Windows.")
    PlantTagApp().mainloop()


if __name__ == "__main__":
    main()
