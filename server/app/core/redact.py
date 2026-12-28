"""Keeps passwords, keys and SNMP communities out of AI prompts, transcripts, the search text, saved chats, logs and error messages.

This is pattern recognition. It knows the usual ways to write a secret (configurations, key=value, plain English, common Urdu and Pashto
words) and prefers to remove too much. A secret that nothing announces ("the gate word is bluebird") cannot be recognised by any pattern.
"""
import logging
import re

MARK = "[removed]"
KEY = (r"(?:pass(?:[ _-]?(?:word|wd|phrase|code|key))?|pwd|secret|token|api[ _-]?key|psk|pre[ _-]?shared(?:[ _-]?key)?|private[ _-]?key"
       r"|پاس\s?ورڈ|پاسورڈ|پاسورډ|پټنوم)")
NAMES = r"(?:[\w-]*(?:password|passwd|passphrase|passcode|secret|token|private[-_]?key|preshared[-_]?key|pre[-_]shared[-_]key|psk|api[-_]?key|auth[-_]?key|pwd)|pass|community)"
IS = r"(?:\bis\b|\bare\b|\bwas\b|\bequals\b|\bhai\b|\bhay\b|\bhain\b|\bda\b|\bdy\b|ہے|دی|ده|دا)"
FILL = (r"(?:(?:the|a|an|now|just|my|our|actually|called|set|to|still|probably|same|as|word|following|currently|changed|be|new|simply|always|written|spelled|capital|small|number)\s+)")
# Words that follow "password" or "password is" in normal sentences and are not a secret themselves.
PLAIN = (r"(?:policy|policies|rules?|reset|resets|managers?|protected|protection|expired|expires|expiry|wrong|right|required|unknown|not|correct|incorrect|missing|empty|weak|strong|"
         r"stored|kept|safe|secure|lost|forgotten|needed|different|invalid|refused|rejected|accepted|encrypted|hidden|removed|there|here|what|where|which|who|how|it|that|this|in|on|for|of|from|"
         r"and|or|with|by|at|if|when|only|also|must|should|can|cannot|will|has|have|had|does|did|changes?|length|field|store|vault|authentication|auth|login|prompt|is|are|was|"
         r"none|null|true|false|yes|no|kya|kia|kahan|nahi|nahin)")
END = r"(?![\w-])"

_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
_WG = re.compile(r"(?im)^\s*(?:PrivateKey|PresharedKey)\s*=\s*[A-Za-z0-9+/]{43}=")
_QUOTED = r'"(?:[^"\\\n]|\\.)*"|\'[^\'\n]*\''
_VALUE = rf"(?:{_QUOTED}|[^\s\"',;]\S*)"

# Each rule keeps group 1 and removes the rest of the match, except what group 2 holds.
_RULES = [re.compile(p, f) for p, f in (
    # Whatever looks like a well-known token or password hash, also without any word in front.
    (r"()\b(?:gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|\d{8,10}:[\w-]{35}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*)", re.A),
    (r"()\$(?:\d\w?|argon2id?|y)\$[^\s\"']{6,}", 0),
    (r"(?i)(\bauthorization\s*:\s*(?:bearer|basic)\s+|\bbearer\s+(?=\S{16}))\S+", 0),
    (r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+(?=@)", 0),
    # Device configurations: Cisco, Huawei, SNMP, routing protocols, wireless.
    (r"(?im)(\bsnmp-server\s+community\s+|\bsnmp-agent\s+(?:community\s+)?(?:read\s+|write\s+|target-host\b[^\n]{0,300}?\bsecurityname\s+)(?:cipher\s+|simple\s+)?|\bsnmp(?:v[123]c?)?\s+community\s+(?:string\s+)?(?:is\s+)?)(?!add\b|set\b|print\b|find\b)" + _VALUE, 0),
    (r"(?im)(\bsnmp-server\s+host\s+\S+\s+(?:traps?\s+|informs?\s+)?(?:version\s+(?:1|2c)\s+))\S+", 0),
    (r"(?im)(\bsnmp-(?:server|agent)\b[^\n]{0,300}?\bauth(?:entication-mode)?\s+(?:md5|sha[\w-]*)\s+(?:cipher\s+)?)" + _VALUE, 0),
    (r"(?im)(\bsnmp-(?:server|agent)\b[^\n]{0,300}?\bpriv(?:acy-mode)?\s+(?:des\w*|3des|aes[\w-]*)\s+(?:(?:128|192|256)\s+)?(?:cipher\s+)?)" + _VALUE, 0),
    (r"(?im)(^\s*(?:no\s+)?enable\s+(?:secret|password)\s+(?:level\s+\d+\s+)?(?:\d\s+)?)" + _VALUE, 0),
    (r"(?im)(\b(?:username|local-user|user)\s+\S+[^\n]{0,300}?\b(?:secret|password)\s+(?:(?:\d|cipher|simple|irreversible-cipher)\s+)?)(?!\[removed\]|" + PLAIN + END + r")" + _VALUE, 0),
    (r"(?im)(^\s*(?:ppp\s+(?:chap|pap)\s+(?:sent-username\s+\S+\s+)?|neighbor\s+\S+\s+|peer\s+\S+\s+|vpdn\s+|ftp\s+|set\s+authentication\s+)?password\s+(?:(?:\d|cipher|simple|irreversible-cipher)\s+))" + _VALUE, 0),
    (r"(?im)(^\s*(?:ppp\s+(?:chap|pap)\s+|neighbor\s+\S+\s+|peer\s+\S+\s+)password\s+)" + _VALUE, 0),
    (r"(?i)(\b(?:irreversible-)?cipher\s+)(?=\S*[%$^@#\d])(?!suites?\b|aes|des|3des|\d+\b)" + _VALUE, 0),
    (r"(?im)(\b(?:key-string|message-digest-key\s+\d+\s+md5|authentication-key(?:\s+\d+\s+md5)?|pre-shared-key(?:\s+(?:address\s+\S+\s+key|local|remote))?|wpa-psk\s+(?:ascii|hex)|isakmp\s+key|shared-key)\s+(?:(?:\d|cipher|simple|ascii)\s+)?)" + _VALUE, 0),
    (r"(?im)(^\s*(?:tacacs-server|radius-server|tacacs\b|radius\b|server-private)[^\n]{0,300}?\bkey\s+(?:\d\s+)?)" + _VALUE, 0),
    (r"(?im)(^\s*(?:standby|vrrp|glbp)\s+\d+\s+authentication\s+(?:md5\s+key-string\s+(?:\d\s+)?|text\s+)?)(?!md5\b|text\b)" + _VALUE, 0),
    (r"(?im)(^\s*key\s+(?:0|6|7)\s+)" + _VALUE, 0),
    # name=value, name: value, "name": "value"
    (rf"(?i)(?<![\w-])({NAMES}[\"']?\s*[=:]\s*)(?!\[removed\])" + _VALUE, 0),
    # Plain language with "is": password for the core router is X
    (rf"(?im)(\b{KEY}\b(?!\s*[-_])(?:[ \t]+(?!{IS})[^\s,.;:=]+){{0,7}}?[ \t]*(?:{IS}|=|:)[ \t]*(?=\S){FILL}*)(?!\[removed\]|{PLAIN}{END}[ \t]*(?:$|[.,;!?]|\w))" + _VALUE, 0),
    # Urdu order: password X hai
    (rf"(?im)(\b{KEY}[ \t]+)(?!\[removed\]|{PLAIN}{END}){_VALUE}(?=[ \t]+(?:hai|hay|dy|ہے|دی|ده)(?!\w))", 0),
    # Without "is", if the word looks like a secret: my pass Hunter22
    (rf"(?im)(\b{KEY}[ \t]+(?:string[ \t]+)?)(?!\[removed\])(?=[^\s]*\d)(?=[^\s]*[^\s\d.,;:]|\d{{6}})\S{{4,}}", 0),
    # "login admin password letmein"
    (rf"(?im)(\b(?:username|user|login|account)\b[^\n.]{{0,60}}?\b(?:password|pass|pwd)[ \t]+)(?!\[removed\]|{PLAIN}{END}){_VALUE}", 0),
)]
# In speech a secret is often several words: "the password is hunter two two". Everything up to the end of the sentence goes.
_SPOKEN = [re.compile(p, re.I | re.M) for p in (
    rf"(\b(?:{KEY}|snmp community|community string|pin code)\b(?:[ \t]+(?!{IS})[^\s,.;:=]+){{0,7}}?[ \t,]*(?:{IS}|=|:)[ \t]*(?=\S))(?!\[removed\][.!?\n]|\[removed\]$|(?:not|wrong|expired|required|missing|unknown|correct|incorrect|forgotten|lost|stored|safe)\b)[^.!?\n]+(?:\.(?=\S)[^.!?\n]*)*",
    rf"(\b{KEY}[ \t,]+(?=\S))(?!\[removed\]|{PLAIN}{END})(?!{IS})[^.!?\n]+",
)]
_FILLER = re.compile(rf"(?i)\[removed(?:-\d+)?\]?|\b(?:\d|cipher|simple)\b|{FILL}")
_BLOCK = re.compile(r"(?ims)^(/snmp community\b.*?)(?=^/|\Z)")
_BLOCK_NAME = re.compile(rf"(?i)(\bname=)(?!\[removed\])(?:{_QUOTED}|\S+)")
_NAME = re.compile(rf"(?i)(?:^|[^a-z]){KEY}(?:$|[^a-z])|community")
_HINT = re.compile(rf"(?i){KEY}|pwd|snmp|community|cipher|\bkey\b|key-string|-key|authentication|://|bearer|\$\d|gh[pousr]_|github_pat|AKIA|sk-|xox|eyJ|\d{{8}}:|PRIVATE KEY|pin code")


# Only for text that a person types to the agent, where the values are kept (encrypted) and put in their place.
_TYPED = [re.compile(p, re.I) for p in (
    r"(\b(?:login|credentials?|creds|user(?:name)?|api|ssh|winbox|telnet|access|account)\b\s*(?:is|are|=|:|with|user|login)?\s*(?=[\w.@-]*[a-z])[\w.@-]+\s*/\s*)(?!\d{1,2}\b)" + _VALUE,
    rf"(\bcommunity(?:[ \t]+(?:string|name))?[ \t]*(?:is|=|:|hai)?[ \t]*)(?!{PLAIN}{END}|(?:string|name)\b)" + _VALUE,
    r"(\bsnmp[ \t]*(?:v?(?:1|2c?)\b)?[ \t]*(?:is|=|:)?[ \t]*)(?!v?[123]c?\b|port\b)(?:public\b|private\b|(?=\S*\d)(?=\S*[a-z])\S{4,})",
    r"(\bauth(?:entication)?(?:[ \t]+(?:password|pass|key))?[ \t]*(?:is|=|:)?[ \t]*(?:(?:md5|sha[\d-]*)[ \t]+)(?:password[ \t]+)?)" + _VALUE,
    r"(\bpriv(?:acy)?(?:[ \t]+(?:password|pass|key))?[ \t]*(?:is|=|:)?[ \t]*(?:(?:des|3des|aes[\d-]*)[ \t]+)(?:password[ \t]+)?)" + _VALUE,
)]


def take_secrets(text: str) -> tuple[str, list[str]]:
    """Return the text with [removed-1], [removed-2] ... in place of its secrets, and the secrets themselves."""
    kept: list[str] = []
    return redact_count(text, keep=kept)[0], kept


def redact_count(text: str, spoken: bool = False, keep: list[str] | None = None) -> tuple[str, int]:
    """Return the text without secrets, and how many were taken out."""
    if not text or keep is None and not _HINT.search(text):
        return text, 0
    n = 0

    def gone(m: re.Match) -> str:
        nonlocal n
        kept = m[1] or ""
        cut = m[0][len(kept):]
        left = MARK[:-1] in cut or m.string[m.end():m.end() + 40].lstrip().startswith(MARK)
        if left and not _FILLER.sub("", cut.replace(MARK, " ") + " ").strip(" \t\"'.,;:()[]"):
            return m[0]  # only what an earlier pass has left
        if keep is not None:
            if left:
                return m[0]
            value = cut.strip().rstrip(",;")
            quoted = len(value) > 1 and value[0] in "\"'" and value[-1] == value[0]
            keep.append(value[1:-1] if quoted else value.rstrip(".") or value)
            n += 1
            return f"{kept}{MARK[:-1]}-{len(keep)}]" + ("" if quoted else cut.strip()[len(value.rstrip('.')):])
        n += 1
        return kept + MARK

    def pem(m: re.Match) -> str:
        nonlocal n
        n += 1
        if keep is not None:
            keep.append(m[0])
            return f"{MARK[:-1]}-{len(keep)}]"
        return "[private key removed]"
    text = _PEM.sub(pem, text)
    text = _BLOCK.sub(lambda b: _BLOCK_NAME.sub(gone, b[0]), text)
    for r in (_SPOKEN if spoken else []) + (_TYPED if keep is not None else []) + _RULES:
        text = r.sub(gone, text)
    return text, n


def redact(text: str, spoken: bool = False) -> str:
    return redact_count(text, spoken)[0]


def has_secret(text: str, spoken: bool = False) -> bool:
    return redact_count(text, spoken)[1] > 0


def has_private_key(text: str) -> bool:
    return bool(_WG.search(text) or "PRIVATE KEY-----" in text)


def clean(value):
    """Redact every text inside a nested structure; whole values under a secret-like name are dropped."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: MARK if isinstance(v, str) and v and v != "[redacted]" and _NAME.search(str(k)) else clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


class LogFormatter(logging.Formatter):
    """The last line of defence: also a secret inside an exception text does not reach the log."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging() -> None:
    h = logging.StreamHandler()
    h.setFormatter(LogFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[h], force=True)
    for name in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error"):  # uvicorn brings its own handlers; use ours
        x = logging.getLogger(name)
        x.handlers, x.propagate = [], True
    logging.getLogger("uvicorn.access").disabled = True  # these lines contain search words; nginx logs the requests without them
