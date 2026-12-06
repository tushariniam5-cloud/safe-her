from io import BytesIO
import os
import re
import sqlite3
import uuid

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

from app.repositories import users

MAX_PROFILE_IMAGE_SIZE = 3 * 1024 * 1024
MAX_IMAGE_DIMENSION = 4096
MAX_IMAGE_PIXELS = 16_000_000
_PHONE_PATTERN = re.compile(r"^[+0-9().\-\s]*$")
_SUPPORTED_IMAGE_FORMATS = {
    "JPEG": ("jpg", "JPEG"),
    "PNG": ("png", "PNG"),
    "WEBP": ("webp", "WEBP"),
}


class ProfileError(ValueError):
    pass


def get_profile(user_id):
    return users.get_user_by_id(user_id)


def update_profile(user_id, full_name, phone_number, city, picture_file=None):
    full_name = full_name.strip() if isinstance(full_name, str) else ""
    phone_number = phone_number.strip() if isinstance(phone_number, str) else ""
    city = city.strip() if isinstance(city, str) else ""

    if not full_name or len(full_name) > 100:
        raise ProfileError("Enter a name of 1 to 100 characters.")
    if len(city) > 100:
        raise ProfileError("City or region must be 100 characters or fewer.")
    if len(phone_number) > 20 or not _PHONE_PATTERN.fullmatch(phone_number):
        raise ProfileError("Enter a valid phone number.")
    if phone_number and sum(character.isdigit() for character in phone_number) < 7:
        raise ProfileError("Enter a valid phone number.")

    current_user = users.get_user_by_id(user_id)
    if current_user is None:
        raise ProfileError("Your account could not be found.")

    new_picture = None
    if picture_file is not None and picture_file.filename:
        new_picture = _store_profile_picture(picture_file)

    try:
        updated = users.update_profile(
            user_id, full_name, phone_number, city, new_picture
        )
    except sqlite3.Error:
        if new_picture:
            _delete_picture(new_picture)
        raise

    if not updated:
        if new_picture:
            _delete_picture(new_picture)
        raise ProfileError("Your profile could not be updated.")

    if new_picture and current_user["profile_picture"]:
        _delete_picture(current_user["profile_picture"])
    return users.get_user_by_id(user_id)


def _store_profile_picture(uploaded_file):
    try:
        image_data = uploaded_file.stream.read(MAX_PROFILE_IMAGE_SIZE + 1)
    finally:
        uploaded_file.close()
    if not image_data:
        raise ProfileError("Choose a valid JPEG, PNG, or WebP image.")
    if len(image_data) > MAX_PROFILE_IMAGE_SIZE:
        raise ProfileError("Profile pictures must be 3 MB or smaller.")

    try:
        with Image.open(BytesIO(image_data)) as image:
            image_format = image.format
            image_width, image_height = image.size
            if image_format not in _SUPPORTED_IMAGE_FORMATS:
                raise ProfileError("Choose a JPEG, PNG, or WebP image.")
            if (
                image_width > MAX_IMAGE_DIMENSION
                or image_height > MAX_IMAGE_DIMENSION
                or image_width * image_height > MAX_IMAGE_PIXELS
            ):
                raise ProfileError("The image dimensions are too large.")
            if getattr(image, "n_frames", 1) != 1:
                raise ProfileError("Animated images are not supported.")
            image.verify()

        extension, output_format = _SUPPORTED_IMAGE_FORMATS[image_format]
        with Image.open(BytesIO(image_data)) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((512, 512))
            if output_format == "JPEG":
                image = image.convert("RGB")
            else:
                image = image.convert(
                    "RGBA" if "A" in image.getbands() else "RGB"
                )
            normalized_image = BytesIO()
            if output_format == "JPEG":
                image.save(
                    normalized_image, format=output_format, quality=85, optimize=True
                )
            elif output_format == "PNG":
                image.save(normalized_image, format=output_format, optimize=True)
            else:
                image.save(
                    normalized_image, format=output_format, quality=85, method=6
                )
    except ProfileError:
        raise
    except (
        Image.DecompressionBombError,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ) as error:
        raise ProfileError("Choose a valid JPEG, PNG, or WebP image.") from error

    filename = f"{uuid.uuid4().hex}.{extension}"
    folder = current_app.config["PROFILE_PICTURE_FOLDER"]
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    try:
        with open(path, "xb") as output_file:
            output_file.write(normalized_image.getvalue())
    except OSError:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        raise
    return filename


def _delete_picture(filename):
    if not filename or os.path.basename(filename) != filename:
        return
    path = os.path.join(current_app.config["PROFILE_PICTURE_FOLDER"], filename)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
