"""Find and mask secrets. Runs before any text reaches the database."""
import math
import re
from urllib.parse import urlsplit

MASK = "\u2022" * 8

# (type shown in the graph, pattern). The whole match is replaced.
_TOKENS = [
    ("Private key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("GitLab token", re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}")),
    ("Slack token", re.compile(r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}")),
    ("Slack webhook", re.compile(r"hooks\.slack\.com/services/[A-Za-z0-9/_-]+")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("Stripe key", re.compile(r"\b[srp]k_(?:live|test)_[A-Za-z0-9]{10,}")),
    ("API key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")),
]
_BEARER = re.compile(r"\b(Bearer|Basic)(\s+)([A-Za-z0-9._~+/=-]{12,})", re.I)
_URL_LOGIN = re.compile(r"(\b[a-z][a-z0-9+.-]*://)([^\s/@]+)@", re.I)

_NAMES = (r"password|passwd|passphrase|passcode|pwd|secret|token|credentials?|"
          r"(?:api|access|secret|private|auth|encryption)[ _-]?key")
# password: x   DB_PASSWORD=x   **Token:** `x`   | password | x |   "secret": "x"
_ASSIGNED = re.compile(
    rf"((?:\b|_)(?:{_NAMES})[\s*_`\"']{{0,4}}[:=|][ \t*_`\"'|]{{0,6}})([^\s\"'`|,;]+)", re.I)
# password is x. Needs a digit, symbol or quotes, so "the password is stored..." is left alone.
_SPOKEN = re.compile(rf"((?:\b|_)(?:{_NAMES})\s+(?:is|was)\s+)([\"'`]?)([^\s\"'`]+)", re.I)
_NOT_SECRET = {"none", "null", "nil", "true", "false", "yes", "no", "string", "str", "required",
               "optional", "unset", "empty", "todo", "redacted", "hidden", "n/a", "---"}
_LONG = re.compile(r"(?<![A-Za-z0-9_+=])[A-Za-z0-9_+=]{32,}(?![A-Za-z0-9_+=])")


def _kind_of(name):
    name = name.lower()
    if "pass" in name or "pwd" in name:
        return "Password"
    if "token" in name:
        return "Token"
    if "key" in name:
        return "API key"
    return "Secret"


def _entropy(s):
    return -sum((n := s.count(c) / len(s)) * math.log2(n) for c in set(s))


def mask(text):
    """Return (masked text, sorted list of secret types found)."""
    found = set()

    for kind, pattern in _TOKENS:
        text, n = pattern.subn(MASK, text)
        if n:
            found.add(kind)

    def bearer(m):
        found.add("Token")
        return m[1] + m[2] + MASK
    text = _BEARER.sub(bearer, text)

    def login(m):
        if MASK in m[2]:
            return m[0]
        found.add("URL login")
        return m[1] + MASK + "@"
    text = _URL_LOGIN.sub(login, text)

    def assigned(m):
        value = m[2].strip("*_()[]").rstrip(".")
        if (not value or MASK in value or value.lower() in _NOT_SECRET or value[0] in "$<{"
                or set(value) <= set("-:*.x")
                or (value.isdigit() and "token" in m[1].lower())):
            return m[0]
        found.add(_kind_of(m[1]))
        return m[1] + MASK
    text = _ASSIGNED.sub(assigned, text)

    def spoken(m):
        value = m[3].rstrip(".,;:!?)")
        if not value or MASK in value or not (m[2] or re.search(r"[^A-Za-z'\u2019-]", value)):
            return m[0]
        found.add(_kind_of(m[1]))
        return m[1] + m[2] + MASK + m[3][len(value):]
    text = _SPOKEN.sub(spoken, text)

    def long(m):
        s = m[0]
        mixed = re.search("[a-z]", s) and re.search("[A-Z]", s) and re.search("[0-9]", s)
        if not mixed or _entropy(s) < 3.5:
            return s
        found.add("Possible secret")
        return MASK
    text = _LONG.sub(long, text)
    return text, sorted(found)


def clean_url(url):
    """Keep only scheme, host and path. Drops logins, query strings and fragments."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        host = None
    if not host:
        return "unreadable address"
    return mask(f"{parts.scheme}://{host}{port}{parts.path.rstrip('/')}")[0][:500]
