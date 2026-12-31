"""Prepare the photo or the PDF of a ticket."""

import io

import pillow_heif
from PIL import Image, ImageOps
from pypdf import PdfReader

MAX_SIDE = 1920
MAX_PIXELS = 64_000_000
JPEG_QUALITY = 85
MAX_PDF_PAGES = 3
# A PDF with less text than this is a photo inside a PDF.
MIN_PDF_TEXT = 40
MAX_PDF_TEXT = 6000
FORMATS = ("JPEG", "PNG", "WEBP", "HEIF")
HEIC_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1")

pillow_heif.register_heif_opener()


class PhotoError(ValueError):
    """The file is not a photo or a PDF that the app can read."""


def file_kind(data: bytes) -> str:
    """Return the format by the first bytes, because a name can be wrong."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp" and data[8:12] in HEIC_BRANDS:
        return "heic"
    if data.startswith(b"%PDF-"):
        return "pdf"
    raise PhotoError("Usa una foto (JPG, PNG, WebP o HEIC) o un PDF.")


def open_photo(data: bytes) -> Image.Image:
    """Return the photo upright, as the camera held it, and not larger than the model needs."""
    try:
        photo = Image.open(io.BytesIO(data), formats=FORMATS)
        if photo.width * photo.height > MAX_PIXELS:
            raise PhotoError("La foto es demasiado grande.")
        # A JPEG can be opened at a smaller size, which needs much less memory.
        photo.draft("RGB", (MAX_SIDE, MAX_SIDE))
        upright = ImageOps.exif_transpose(photo).convert("RGB")
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise PhotoError("La foto está dañada.") from error
    upright.thumbnail((MAX_SIDE, MAX_SIDE))
    return upright


def to_jpeg(photo: Image.Image, turn: int = 0) -> bytes:
    """Turn the photo to the right by these degrees and return the bytes of a JPEG."""
    output = io.BytesIO()
    photo.rotate(-turn, expand=True).save(output, "JPEG", quality=JPEG_QUALITY)
    return output.getvalue()


def read_pdf(data: bytes) -> str | Image.Image:
    """Return the text of a PDF, or its largest picture when it has no text."""
    try:
        pages = PdfReader(io.BytesIO(data)).pages[:MAX_PDF_PAGES]
        text = "\n".join(page.extract_text() for page in pages).strip()
        if len(text) >= MIN_PDF_TEXT:
            return text[:MAX_PDF_TEXT]
        pictures = [picture.data or b"" for page in pages for picture in page.images]
    except Exception as error:  # A damaged PDF can raise almost anything.
        raise PhotoError("No se puede leer este PDF.") from error
    if not pictures:
        raise PhotoError("Este PDF no tiene texto ni fotos.")
    return open_photo(max(pictures, key=len))
