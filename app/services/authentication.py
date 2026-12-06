import re

from werkzeug.security import check_password_hash, generate_password_hash

from app.repositories import users

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MIN_PASSWORD_LENGTH = 8
_MAX_PASSWORD_LENGTH = 128


class RegistrationError(ValueError):
    pass


class AuthenticationError(ValueError):
    pass


def register_user(full_name, email, password, confirm_password):
    full_name = full_name.strip() if isinstance(full_name, str) else ""
    email = email.strip().lower() if isinstance(email, str) else ""

    if not full_name or len(full_name) > 100:
        raise RegistrationError("Enter a name of 1 to 100 characters.")
    if len(email) > 254 or not _EMAIL_PATTERN.fullmatch(email):
        raise RegistrationError("Enter a valid email address.")
    if not isinstance(password, str) or not (
        _MIN_PASSWORD_LENGTH <= len(password) <= _MAX_PASSWORD_LENGTH
    ):
        raise RegistrationError("Password must be 8 to 128 characters long.")
    if password != confirm_password:
        raise RegistrationError("The passwords do not match.")

    password_hash = generate_password_hash(password)
    user_id = users.create_user(full_name, email, password_hash)
    if user_id is None:
        raise RegistrationError("An account with that email already exists.")
    return user_id


def authenticate_user(email, password):
    email = email.strip().lower() if isinstance(email, str) else ""
    if (
        not isinstance(password, str)
        or len(password) > _MAX_PASSWORD_LENGTH
        or len(email) > 254
        or not _EMAIL_PATTERN.fullmatch(email)
    ):
        raise AuthenticationError("Invalid email or password.")

    user = users.get_user_by_email(email)
    if user is None or not check_password_hash(user["password_hash"], password):
        raise AuthenticationError("Invalid email or password.")
    return user


def change_password(user_id, current_password, new_password, confirm_password):
    user = users.get_auth_user_by_id(user_id)
    if (
        user is None
        or not isinstance(current_password, str)
        or len(current_password) > _MAX_PASSWORD_LENGTH
        or not check_password_hash(user["password_hash"], current_password)
    ):
        raise AuthenticationError("Current password is incorrect.")
    if not isinstance(new_password, str) or not (
        _MIN_PASSWORD_LENGTH <= len(new_password) <= _MAX_PASSWORD_LENGTH
    ):
        raise AuthenticationError("New password must be 8 to 128 characters long.")
    if new_password != confirm_password:
        raise AuthenticationError("The new passwords do not match.")

    password_hash = generate_password_hash(new_password)
    if not users.update_password_hash(user_id, password_hash):
        raise AuthenticationError("Your account could not be updated.")
