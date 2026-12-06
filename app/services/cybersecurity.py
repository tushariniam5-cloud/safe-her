from ipaddress import ip_address
import re
from urllib.parse import unquote, urlsplit


MAX_MESSAGE_LENGTH = 5000
MAX_URL_LENGTH = 2048

_URL_PATTERN = re.compile(
    r"""(?ix)(?<![\w@])(?:(?:https?://|www\.)[^\s<>()"']+|"""
    r"""(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"""
    r"""[a-z]{2,63}(?::\d{1,5})?(?:[/?#][^\s<>()"']*)?)"""
)
_SPECIAL_SCHEME_PATTERN = re.compile(
    r"\b(?:javascript|data|file):[^\s<>\"']*", re.I
)
_SECRET_PATTERN = re.compile(
    r"\b(?:send|share|tell|give|provide|ask|request|demand|reply(?:\s+with)?|"
    r"forward|enter|submit|confirm|verify)\b[^\n.!?;]{0,60}\b(?:for\s+)?(?:your\s+)?"
    r"(?:otp|one[- ]time(?:\s+(?:password|passcode|code))?|"
    r"verification code|passcode|password|pin)\b"
    r"|\b(?:otp|one[- ]time(?:\s+(?:password|passcode|code))?|"
    r"verification code|passcode|password|pin)\b[^\n.!?;]{0,60}\b(?:send|share|"
    r"tell|give|provide|ask|request|demand|reply|forward|enter|submit|"
    r"confirm|verify)\b",
    re.I | re.S,
)
_PROTECTIVE_SECRET_PATTERN = re.compile(
    r"\b(?:will never|will not|never|don't|do not|shouldn't|should not|"
    r"avoid)\b[^\n.!?;]{0,30}\b(?:send|share|tell|give|provide|ask|request|"
    r"demand|reply|forward|enter|submit|confirm|verify)\b"
    r"[^\n.!?;]{0,60}\b(?:your\s+)?(?:otp|one[- ]time(?:\s+"
    r"(?:password|passcode|code))?|verification code|passcode|password|pin)\b",
    re.I,
)
_EDUCATIONAL_SECRET_PATTERN = re.compile(
    r"\b(?:scammers?|fraudsters?|phishing|scam messages?|fraudulent messages?)\b"
    r"[^\n.!?;]{0,80}\b(?:ask|request|demand|tell|share|send|trick)\b"
    r"[^\n.!?;]{0,60}\b(?:your\s+)?(?:otp|one[- ]time(?:\s+"
    r"(?:password|passcode|code))?|verification code|passcode|password|pin)\b",
    re.I,
)
_URGENCY_PATTERN = re.compile(
    r"\b(?:urgent(?:ly)?|immediately|act now|right away|final warning|"
    r"last chance|within \d+\s*(?:minutes?|hours?)|limited time|"
    r"verify now|respond now|today only)\b",
    re.I,
)
_PAYMENT_REQUEST_PATTERN = re.compile(
    r"\b(?:pay|send|transfer|wire|deposit|buy|purchase|claim|refund)\b"
    r".{0,60}\b(?:money|payment|cash|gift cards?|crypto(?:currency)?|"
    r"bitcoin|funds|bank details|fee|invoice)\b"
    r"|\b(?:gift cards?|crypto(?:currency)?|bitcoin|payment|fee|invoice|"
    r"bank transfer|bank details)\b.{0,60}\b(?:send|pay|transfer|wire|"
    r"deposit|buy|purchase|provide|immediately|now)\b"
    r"|\b(?:pay|send|transfer|wire|deposit)\b.{0,50}"
    r"(?:[$₹€£]\s?\d|\b\d+(?:[.,]\d{2})?\s*(?:usd|inr|rupees?|dollars?)\b)"
    r"|\bpay\s+(?:me|us|them|now|immediately|today)\b",
    re.I | re.S,
)
_IMPERSONATION_PATTERN = re.compile(
    r"\b(?:this is|i am|i'm|we are|we're|calling from|message from)\b"
    r".{0,60}\b(?:your bank|bank|police|government|tax (?:office|department)|"
    r"customs|courier|delivery (?:service|company)|tech(?:nical)? support|"
    r"it department|security team|customer support)\b"
    r"|\b(?:your (?:bank|account|card|package))\b.{0,35}\b(?:locked|"
    r"suspended|blocked|compromised|seized)\b",
    re.I | re.S,
)
_DECEPTIVE_KEYWORD_PATTERN = re.compile(
    r"\b(?:login|log-in|verify|verification|secure|account|update|unlock|"
    r"wallet|payment|gift.?card|password|otp|confirm)\b",
    re.I,
)
_BRAND_DOMAINS = {
    "paypal": ("paypal.com", "paypal.co.uk"),
    "google": (
        "google.com",
        "google.co.uk",
        "google.co.in",
        "google.ca",
        "google.de",
        "google.fr",
    ),
    "amazon": (
        "amazon.com",
        "amazon.co.uk",
        "amazon.in",
        "amazon.ca",
        "amazon.de",
    ),
    "apple": ("apple.com",),
    "microsoft": ("microsoft.com", "live.com", "outlook.com"),
    "netflix": ("netflix.com",),
    "whatsapp": ("whatsapp.com",),
    "instagram": ("instagram.com",),
    "facebook": ("facebook.com", "fb.com"),
}
_BRAND_PATTERN = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(_BRAND_DOMAINS) + r")(?![a-z0-9])",
    re.I,
)
_SHORTENER_DOMAINS = frozenset(
    {
        "bit.ly",
        "tinyurl.com",
        "t.co",
        "is.gd",
        "cutt.ly",
        "shorturl.at",
        "ow.ly",
    }
)


class CybersecurityInputError(ValueError):
    pass


def analyze_message(value):
    message = _validated_text(value, "message", MAX_MESSAGE_LENGTH)
    findings = []

    for secret_match in _SECRET_PATTERN.finditer(message):
        context = _sentence_context(message, secret_match)
        if (
            _PROTECTIVE_SECRET_PATTERN.search(context)
            or _EDUCATIONAL_SECRET_PATTERN.search(context)
        ):
            continue
        findings.append(
            _finding(
                "Request for a login secret",
                "The message appears to ask for an OTP, password, passcode, PIN, or verification code.",
                "high",
            )
        )
        break

    if _URGENCY_PATTERN.search(message):
        findings.append(
            _finding(
                "Urgent or pressuring language",
                "The message pressures you to act quickly or respond within a deadline.",
                "medium",
            )
        )

    payment_match = _PAYMENT_REQUEST_PATTERN.search(message)
    if payment_match:
        payment_text = payment_match.group(0).lower()
        severity = (
            "high"
            if re.search(r"\b(?:gift cards?|crypto(?:currency)?|bitcoin|wire)\b", payment_text)
            else "medium"
        )
        findings.append(
            _finding(
                "Unusual payment request",
                "The message appears to request money, payment details, a transfer, or a hard-to-reverse payment method.",
                severity,
            )
        )

    if _IMPERSONATION_PATTERN.search(message):
        findings.append(
            _finding(
                "Possible organization impersonation",
                "The sender claims to represent an organization or authority, or uses an account-threat claim.",
                "medium",
            )
        )

    links = _extract_links(message)
    for link in links:
        try:
            url_result = analyze_url(link)
        except CybersecurityInputError:
            findings.append(
                _finding(
                    "Unusually long link",
                    "A link in the message exceeds the URL analyzer's length limit. Do not open it.",
                    "medium",
                )
            )
            continue
        if url_result["risk_level"] != "Low":
            descriptions = "; ".join(
                item["detail"] for item in url_result["findings"]
            )
            findings.append(
                _finding(
                    "Suspicious link pattern",
                    f"A link in the message has these warning signs: {descriptions}",
                    _severity_for_level(url_result["risk_level"]),
                )
            )

    return _result(findings, "message")


def analyze_url(value):
    url = _validated_text(value, "URL", MAX_URL_LENGTH)
    findings = []
    scheme_match = re.match(r"^([a-z][a-z0-9+.-]*):", url, re.I)

    try:
        parsed = urlsplit(url if scheme_match else f"//{url}")
    except ValueError:
        findings.append(
            _finding(
                "Unusual URL structure",
                "The URL could not be parsed into a normal web address.",
                "high",
            )
        )
        return _result(findings, "url")

    scheme = parsed.scheme.lower()
    if scheme and scheme not in {"http", "https"}:
        dangerous = scheme in {"javascript", "data", "file"}
        findings.append(
            _finding(
                "Non-web URL scheme",
                f"The URL uses the “{scheme}” scheme instead of a standard web address.",
                "high" if dangerous else "medium",
            )
        )

    try:
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        host = None
        port = None
        findings.append(
            _finding(
                "Invalid host or port structure",
                "The host or port portion of this URL is malformed.",
                "high",
            )
        )

    if "@" in parsed.netloc or "%40" in parsed.netloc.lower():
        findings.append(
            _finding(
                "Embedded user information",
                "The URL includes an @ sign or encoded @ in its host section, which can disguise the actual destination.",
                "high",
            )
        )

    if not host:
        if not any(item["title"] == "Non-web URL scheme" for item in findings):
            findings.append(
                _finding(
                    "Missing or unclear host",
                    "A normal web domain or IP address could not be identified.",
                    "medium",
                )
            )
        return _result(findings, "url")

    normalized_host = host.rstrip(".").lower()
    if not normalized_host:
        findings.append(
            _finding(
                "Missing host",
                "The URL does not contain a usable host name.",
                "high",
            )
        )
        return _result(findings, "url")

    try:
        ip_address(normalized_host)
    except ValueError:
        pass
    else:
        findings.append(
            _finding(
                "IP address used as the host",
                "This URL uses an IP address (a numeric network address) instead of a named domain. That can obscure who operates the destination, but IP-based URLs are not automatically malicious; some legitimate services use them.",
                "medium",
            )
        )

    labels = normalized_host.split(".")
    if (
        any(label.startswith("xn--") for label in labels)
        or not normalized_host.isascii()
    ):
        findings.append(
            _finding(
                "Internationalized or encoded domain",
                "The host contains non-ASCII or punycode text that can make look-alike domains harder to recognize.",
                "high",
            )
        )

    decoded_host_path = unquote(f"{normalized_host}{parsed.path} {parsed.query}")
    brand_match = _BRAND_PATTERN.search(normalized_host)
    if brand_match:
        brand = brand_match.group(0).lower()
        official_domains = _BRAND_DOMAINS[brand]
        if not any(
            normalized_host == domain
            or normalized_host.endswith(f".{domain}")
            for domain in official_domains
        ):
            findings.append(
                _finding(
                    "Brand name outside its apparent domain",
                    f"The text “{brand}” appears in the address, but not in its final domain labels.",
                    "high",
                )
            )

    if len(labels) > 5:
        findings.append(
            _finding(
                "Unusually complex host name",
                "The host has many subdomain levels, making the actual site owner harder to identify.",
                "medium",
            )
        )

    if _DECEPTIVE_KEYWORD_PATTERN.search(decoded_host_path):
        findings.append(
            _finding(
                "Account or verification wording",
                "The host or path contains login, account, verification, payment, or similar wording often used to create false trust or urgency.",
                "medium",
            )
        )

    if any(
        normalized_host == domain or normalized_host.endswith(f".{domain}")
        for domain in _SHORTENER_DOMAINS
    ):
        findings.append(
            _finding(
                "Link-shortening service",
                "The address uses a link shortener, which hides the final destination.",
                "medium",
            )
        )

    expected_port = 80 if scheme == "http" else 443
    if port is not None and port != expected_port:
        findings.append(
            _finding(
                "Unusual web port",
                f"The address uses port {port}, rather than the usual port for this web scheme.",
                "medium",
            )
        )

    if len(url) > 200:
        findings.append(
            _finding(
                "Unusually long address",
                "The URL is unusually long and may obscure its destination or parameters.",
                "medium",
            )
        )

    return _result(findings, "url")


def _validated_text(value, label, maximum):
    if not isinstance(value, str):
        raise CybersecurityInputError(f"Enter a {label.lower()} to analyze.")
    text = value.strip()
    if not text:
        raise CybersecurityInputError(f"Enter a {label.lower()} to analyze.")
    if len(text) > maximum:
        raise CybersecurityInputError(
            f"The {label.lower()} must be {maximum} characters or fewer."
        )
    return text


def _extract_links(message):
    matches = [
        match.group(0).rstrip(".,;:!?)]}")
        for match in _URL_PATTERN.finditer(message)
    ]
    matches.extend(
        match.group(0).rstrip(".,;:!?)]}")
        for match in _SPECIAL_SCHEME_PATTERN.finditer(message)
    )
    return list(dict.fromkeys(matches))


def _sentence_context(message, match):
    separators = ".!?;\n"
    sentence_start = max(
        (message.rfind(separator, 0, match.start()) for separator in separators),
        default=-1,
    ) + 1
    sentence_endings = [
        position
        for separator in separators
        if (position := message.find(separator, match.end())) != -1
    ]
    sentence_end = min(sentence_endings, default=len(message))
    return message[sentence_start:sentence_end]


def _finding(title, detail, severity):
    return {"title": title, "detail": detail, "severity": severity}


def _severity_for_level(level):
    return {"High": "high", "Medium": "medium", "Low": "low"}[level]


def _result(findings, analysis_type):
    high_count = sum(item["severity"] == "high" for item in findings)
    medium_count = sum(item["severity"] == "medium" for item in findings)
    if high_count or medium_count >= 2:
        risk_level = "High"
    elif medium_count:
        risk_level = "Medium"
    else:
        risk_level = "Low"

    if risk_level == "High":
        guidance = [
            "Do not click links, reply, pay, or share OTPs, passwords, or verification codes.",
            "Contact the organization through its official app, website, or a number you already trust.",
            "If you already shared account details or payment, contact your bank or service provider using an official channel.",
        ]
    elif risk_level == "Medium":
        guidance = [
            "Pause and verify the sender using a separate, trusted contact method.",
            "Do not share login codes or payment details, and avoid opening unexpected links.",
        ]
    else:
        guidance = [
            "No listed warning signs were detected. That does not prove the message or URL is safe.",
            "Verify unexpected requests independently and never share login codes with someone who contacts you.",
        ]

    return {
        "analysis_type": analysis_type,
        "risk_level": risk_level,
        "findings": findings,
        "guidance": guidance,
        "disclaimer": (
            "This is an explainable rule-based check, not an AI verdict. "
            "It can miss scams or flag legitimate content; it cannot guarantee safety."
        ),
    }
