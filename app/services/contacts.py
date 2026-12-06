import re

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat

from app.repositories import contacts

RELATIONSHIPS = ("Parent", "Sibling", "Friend", "Guardian", "Other")
_RELATIONSHIPS_BY_KEY = {
    relationship.casefold(): relationship for relationship in RELATIONSHIPS
}
_PHONE_INPUT_PATTERN = re.compile(r"^\+[0-9\s().-]+$")
_MAX_PHONE_INPUT_LENGTH = 64


class ContactValidationError(ValueError):
    pass


def list_user_contacts(user_id):
    return contacts.list_contacts(user_id)


def get_user_contact(user_id, contact_id):
    return contacts.get_contact(user_id, contact_id)


def add_contact(
    user_id, full_name, phone_number, relationship, sms_consent=False
):
    full_name, phone_number, relationship = _validate_contact(
        full_name, phone_number, relationship
    )
    return contacts.create_contact(
        user_id,
        full_name,
        phone_number,
        relationship,
        sms_consent=sms_consent,
    )


def update_contact(
    user_id,
    contact_id,
    full_name,
    phone_number,
    relationship,
    sms_consent=False,
):
    full_name, phone_number, relationship = _validate_contact(
        full_name, phone_number, relationship
    )
    if not contacts.update_contact(
        user_id,
        contact_id,
        full_name,
        phone_number,
        relationship,
        sms_consent=sms_consent,
    ):
        return None
    return contacts.get_contact(user_id, contact_id)


def remove_contact(user_id, contact_id):
    return contacts.delete_contact(user_id, contact_id)


def _validate_contact(full_name, phone_number, relationship):
    full_name = full_name.strip() if isinstance(full_name, str) else ""
    phone_number = (
        phone_number.strip() if isinstance(phone_number, str) else ""
    )
    relationship_key = (
        relationship.strip().casefold()
        if isinstance(relationship, str)
        else ""
    )

    if not full_name or len(full_name) > 100:
        raise ContactValidationError("Enter a name of 1 to 100 characters.")
    if len(phone_number) > _MAX_PHONE_INPUT_LENGTH or not _PHONE_INPUT_PATTERN.fullmatch(
        phone_number
    ):
        raise ContactValidationError(
            "Enter a valid phone number with its + country calling code."
        )
    try:
        parsed_number = phonenumbers.parse(phone_number, None)
    except NumberParseException as error:
        raise ContactValidationError(
            "Enter a valid phone number with its + country calling code."
        ) from error

    if (
        parsed_number.extension
        or not phonenumbers.is_possible_number(parsed_number)
        or not phonenumbers.is_valid_number(parsed_number)
    ):
        raise ContactValidationError(
            "Enter a valid phone number with its + country calling code."
        )

    normalized_relationship = _RELATIONSHIPS_BY_KEY.get(relationship_key)
    if normalized_relationship is None:
        raise ContactValidationError("Choose a valid relationship.")

    return (
        full_name,
        phonenumbers.format_number(parsed_number, PhoneNumberFormat.E164),
        normalized_relationship,
    )
