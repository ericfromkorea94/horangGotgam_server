"""Read a single order image. Local OCR needs no cloud credentials."""
import io
import os
from pathlib import Path
import subprocess


def prepare_image(raw):
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
        if image.width * image.height > 20_000_000:
            raise ValueError("Image too large")
        image = ImageOps.exif_transpose(image)
        image.thumbnail((2400, 3000))
        if "A" in image.getbands() or "transparency" in image.info:
            rgba = image.convert("RGBA")
            background = Image.new("RGB", image.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            image = background
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue()


def detect_text(content):
    # Preserve the existing Vision integration only for deployments with a dedicated key.
    key = os.getenv("VISION_CREDENTIALS")
    legacy = Path("haranggotgam-22ece62e15d4.json")
    if not key and legacy.is_file():
        key = str(legacy)
    if key and not os.environ.get("HORANG_DEV_SQLITE"):
        from google.cloud import vision
        client = vision.ImageAnnotatorClient.from_service_account_file(key)
        response = client.text_detection(image=vision.Image(content=content), timeout=12, retry=None)
        if response.error.message:
            raise RuntimeError("Vision OCR failed")
        return response.text_annotations[0].description.strip() if response.text_annotations else ""

    # The Korean model also reads Latin characters and phone numbers. Adding
    # a second English pass misclassifies short Korean product names as digits.
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "kor", "--psm", "6"],
        input=content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={"PATH": os.environ["PATH"], "OMP_THREAD_LIMIT": "1"},
        timeout=15, check=True,
    )
    return result.stdout.decode("utf-8").strip()
