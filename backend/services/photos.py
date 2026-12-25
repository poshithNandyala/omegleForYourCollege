"""Validate and resize profile photos before uploading them to Cloudinary."""

import os
from io import BytesIO

import cloudinary.uploader
from fastapi import HTTPException
from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024


def store_photo(raw: bytes, user_id: str) -> str:
    if not os.getenv("CLOUDINARY_URL"):
        raise HTTPException(503, "Profile photo uploads are not configured.")
    output = BytesIO()
    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > 16_000_000:
                raise HTTPException(413, "Choose a photo up to 16 megapixels.")
            image.thumbnail((512, 512))
            clean = ImageOps.exif_transpose(image).convert("RGB")
            clean.info.clear()
            clean.save(output, "JPEG", quality=85)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(400, "Choose a valid JPEG, PNG or WebP image.")
    output.seek(0)
    try:
        result = cloudinary.uploader.upload(
            output,
            public_id=f"campuslink/profiles/{user_id}",
            resource_type="image",
            overwrite=True,
            invalidate=True,
            timeout=15,
        )
        return result["secure_url"]
    except Exception:
        raise HTTPException(502, "Photo upload failed. Try again later.") from None
