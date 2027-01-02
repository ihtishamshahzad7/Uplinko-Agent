"""Rules for instructions that are not about cables and addresses: groups, sites, organizations, reminders, preferences, yes and no."""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

POLITE = r"^\s*(?:(?:please|pls|kindly|ok|okay|hey|now|also|and|then|agent|uplinko|can you|could you|i want (?:you )?to|i need (?:you )?to)[,\s]+)*"
COUNTRIES = r"(?:Pakistan|India|UAE|Oman|Qatar|Kuwait|Bahrain|Saudi Arabia|Afghanistan|Bangladesh|UK|USA)"


@dataclass
class Named:
    """A group, site or organization as the person described it."""
    kind: str = "group"
    name: str = ""
    code: str = ""
    description: str = ""
    location: str = ""
    organization: str = ""
    parent: str = ""


@dataclass
class Assign:
    subject: str          # the words for the device: a name, "it", "the new switch"
    kind: str             # group, site
    target: str           # a name, or "" for "that site"


@dataclass
class Remind:
    text: str = ""
    due: datetime | None = None   # local time of the person
    repeat: str = "none"


_MAKE = re.compile(POLITE + r"(?:create|add|make|set\s*up|register|open|build|start|new)\s+(?:me\s+|us\s+)?(?:a\s+|an\s+|the\s+)?(?:new\s+)?(?:device\s+|network\s+|support\s+)?(group|site|organi[sz]ation|company)\b"
                   r"(?:\s*(?:called|named|with\s+(?:the\s+)?name|by\s+the\s+name(?:\s+of)?|name)\b)?\s*(?:is\b|[:=,-])?\s*(.+)$", re.I | re.S)
_MAKE_RU = re.compile(POLITE + r"(?:(?:ek|aik)\s+)?(?:naya\s+|nayi\s+|new\s+)?(group|site)\s+(?:banao|bana\s*do|banado|bana\s*dein|banayein|add\s+karo|create\s+karo)\s*(?:jis\s+ka\s+naam|naam|name)?\s*[:=,-]?\s*(.+)$", re.I | re.S)
_MAKE_RU2 = re.compile(POLITE + r"(.+?)\s+(?:(?:ke\s+)?naam\s+(?:ka|se|ki)\s+|ka\s+|ki\s+)?(?:(?:ek|aik)\s+)?(?:naya\s+|nayi\s+|new\s+)?(group|site)\s+(?:banao|bana\s*do|banado|bana\s*dein|add\s+karo|create\s+karo)\b\s*(.*)$", re.I | re.S)
_STOP = r"(?=\s*[,;|]?\s*\b(?:code|description|desc|organi[sz]ation|company|parent|under|location|located|city|network)\b\s*(?:is\b|[:=]|\w)|$)"
_CODE = re.compile(r"[A-Za-z]{1,8}[\s-]?\d{1,8}")


def _take(body: str, pattern: str) -> tuple[str, str]:
    m = re.search(pattern, body, re.I | re.S)
    return (body[:m.start()] + " " + body[m.end():], m[1].strip(" ,.;|\"'“”")) if m else (body, "")


def place(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip(" ,.")
    return re.sub(rf"(?<![,\s])\s+({COUNTRIES})$", r", \1", s)  # speech has no commas: "Sargodha Pakistan"


def make(seg: str) -> Named | None:
    if m := _MAKE.match(seg):
        kind, body = m[1].lower(), m[2]
    elif m := _MAKE_RU.match(seg):
        kind, body = m[1].lower(), m[2]
    elif m := _MAKE_RU2.match(seg):
        kind, body = m[2].lower(), f"{m[1]}, {m[3]}"
    else:
        return None
    x = Named({"organisation": "organization", "company": "organization"}.get(kind, kind))
    body = body.strip().rstrip(".")
    body, loc = _take(body, r"[,;|]?\s*\b(?:location|located|city|place)\b\s*(?:is\b|in\b|at\b|[:=])?\s*(.+?)" + _STOP)
    body, x.code = _take(body, r"[,;|]?\s*\b(?:with\s+)?code\b\s*(?:is\b|number\b|[:=])?\s*([\w-]+(?:\s\d+)?)")
    body, x.description = _take(body, r"[,;|]?\s*\b(?:description|desc|purpose)\b\s*(?:is\b|[:=])?\s*(.+?)" + _STOP)
    body, x.organization = _take(body, r"[,;|]?\s*\b(?:(?:in|for|of|under)\s+)?(?:the\s+)?(?:organi[sz]ation|company)\b\s*(?:is\b|[:=])?\s*(.+?)" + _STOP) if x.kind != "organization" else (body, "")
    body, x.parent = _take(body, r"[,;|]?\s*\b(?:parent(?:\s+group)?|under(?:\s+(?:the\s+)?group)?)\b\s*(?:is\b|[:=])?\s*(.+?)" + _STOP)
    body = re.sub(r"[,;|]?\s*\b(?:in|to|for|on)\s+(?:the\s+|my\s+)?(?:network\s+\S+|[\w &-]+?\s+network)\s*$", "", body, flags=re.I)
    if not loc and (m := re.search(r"[,\s]+(?:in|at)\s+(?:the\s+)?([A-Z][\w-]*(?:[\s,]+[A-Z][\w-]*){0,3})\s*$|[,\s]+([A-Z][\w-]*)\s+(?:mein|main|me)\b\s*$", body)):
        body, loc = body[:m.start()], m[1] or m[2]
    x.location, x.description = place(loc), x.description.strip(" ,;|")
    body = body.strip().strip(",;|").strip()
    parts = [p.strip(" \"'“”.") for p in re.split(r"\s*\|\s*" if "|" in body else r"\s*[,;/]\s*|\s+[-–]\s+", body)]
    parts = [p for p in parts if p]
    if not parts:
        return x
    x.name, more = parts[0][:160], []
    for p in parts[1:]:
        if not x.code and _CODE.fullmatch(p):
            x.code = p
        else:
            more.append(p)
    x.code = re.sub(r"\s+", "", x.code)[:64]
    x.description = x.description or ", ".join(more)
    if x.kind == "site" and not x.location and x.description:
        x.location, x.description = x.description, ""
    return x


_ASSIGN = re.compile(POLITE + r"(?:add|move|put|assign|attach|place)\s+(.+?)\s+(?:to|in|into|under|inside)\s+(.+?)[.!]*$", re.I)


def assign(seg: str) -> Assign | None:
    m = _ASSIGN.match(seg)
    if not m:
        return None
    subject, target = m[1].strip(), m[2].strip()
    if re.fullmatch(r"it|that|this|there|that\s+one", target, re.I):
        return Assign(subject, "", "")
    if t := re.fullmatch(r"(?:that|this|the\s+same|the)\s+(group|site)", target, re.I):
        return Assign(subject, t[1].lower(), "")
    if t := re.fullmatch(r"(?:the\s+)?(group|site)\s+(?:called\s+|named\s+)?(.+)", target, re.I):
        return Assign(subject, t[1].lower(), t[2].strip(" \"'“”"))
    if t := re.fullmatch(r"(?:the\s+)?(.+?)\s+(group|site)", target, re.I):
        return Assign(subject, t[2].lower(), t[1].strip(" \"'“”"))
    return None


# ---------------------------------------------------------------- reminders
_REMIND = re.compile(POLITE + r"(?:remind\s+(?:me|us)|(?:set|create|add|make)\s+(?:me\s+)?(?:a\s+)?(?:new\s+)?reminder|reminder)\b\s*[:,-]?\s*(.*)$", re.I | re.S)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_DAY, _MONTH = r"(mon|tues|wednes|thurs|fri|satur|sun)day", "(" + "|".join(f"{m[:3]}(?:{m[3:]})?" if len(m) > 3 else m for m in MONTHS) + r")\.?"


def when(text: str, now: datetime) -> tuple[datetime | None, str, str]:
    """(date and time, repeat, the words that are left). None = the text says no time. now is the local time of the person."""
    rest, day, clock, repeat, exact = f" {text} ", None, None, "none", None

    def take(p: str) -> re.Match | None:
        nonlocal rest
        m = re.search(p, rest, re.I)
        if m:
            rest = rest[:m.start()] + " " + rest[m.end():]
        return m
    if m := take(r"\b(?:in|after)\s+(\d{1,3}|an?|one|two|three)\s+(minute|min|hour|day|week|month)s?\b"):
        n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}.get(m[1].lower()) or int(m[1])
        unit = m[2].lower()
        step = {"minute": timedelta(minutes=n), "min": timedelta(minutes=n), "hour": timedelta(hours=n), "day": timedelta(days=n), "week": timedelta(weeks=n), "month": timedelta(days=30 * n)}[unit]
        if unit in ("minute", "min", "hour"):
            exact = now + step
        else:
            day = (now + step).date()
    if m := take(rf"\bevery\s+{_DAY}\b"):
        repeat, day = "weekly", _next(now, m[1])
    elif take(r"\b(?:every\s+day|daily|each\s+day|har\s+roz)\b"):
        repeat = "daily"
    elif take(r"\b(?:every\s+week|weekly)\b"):
        repeat = "weekly"
    elif take(r"\b(?:every\s+month|monthly)\b"):
        repeat = "monthly"
    elif take(r"\b(?:every\s+year|yearly|annually)\b"):
        repeat = "yearly"
    if take(r"\b(?:the\s+)?day\s+after\s+tomorrow\b"):
        day = (now + timedelta(days=2)).date()
    elif take(r"\b(?:tomorrow|kal)\b"):
        day = (now + timedelta(days=1)).date()
    elif take(r"\b(?:today|tonight|aaj)\b"):
        day = now.date()
    elif m := take(rf"\b(?:on\s+|next\s+|this\s+|coming\s+)*{_DAY}\b"):
        day = day or _next(now, m[1])
    elif m := take(r"\b(?:on\s+)?(\d{4})-(\d{2})-(\d{2})\b"):
        day = _date(int(m[1]), int(m[2]), int(m[3]))
    elif m := take(rf"\b(?:on\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}(?:\s+(\d{{4}}))?\b"):
        day = _near(now, m[2], int(m[1]), m[3])
    elif m := take(rf"\b(?:on\s+)?{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b"):
        day = _near(now, m[1], int(m[2]), m[3])
    if m := take(r"\b(?:at\s+|by\s+|around\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|baje)(?!\w)|\b(?:at\s+|by\s+)(\d{1,2})(?::(\d{2}))?\b|\b(\d{1,2}):(\d{2})\b"):
        h, mi, half = int(m[1] or m[4] or m[6]), int(m[2] or m[5] or m[7] or 0), (m[3] or "").lower()
        if half.startswith("p") and h < 12:
            h += 12
        elif half.startswith("a") and h == 12:
            h = 0
        clock = (h, mi) if h < 24 and mi < 60 else None
    for words, hour in ((r"\b(?:at\s+)?noon\b", 12), (r"\b(?:in\s+the\s+)?(?:morning|subah)\b", 9), (r"\b(?:in\s+the\s+)?(?:afternoon|dopahar)\b", 14), (r"\b(?:in\s+the\s+)?(?:evening|shaam|sham)\b", 18), (r"\b(?:at\s+)?(?:night|raat)\b", 21)):
        if take(words):
            clock = (clock[0] + 12, clock[1]) if clock and hour >= 14 and clock[0] < 12 else clock or (hour, 0)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.;:-")
    if exact:
        return exact.replace(second=0, microsecond=0), repeat, rest
    if day is None and clock is None and repeat == "none":
        return None, repeat, rest
    h, mi = clock or (9, 0)
    due = datetime.combine(day or now.date(), datetime.min.time()).replace(hour=h, minute=mi, tzinfo=now.tzinfo)
    if day is None and due <= now:
        due += timedelta(days=1)
    return due, repeat, rest


def _date(y: int, m: int, d: int):
    try:
        return datetime(y, m, d).date()
    except ValueError:
        return None


def _next(now: datetime, name: str):
    n = [d.startswith(name.lower()) for d in DAYS].index(True)
    return (now + timedelta(days=(n - now.weekday()) % 7 or 7)).date()


def _near(now: datetime, month: str, day: int, year: str | None):
    m = [x[:3] for x in MONTHS].index(month.lower()[:3]) + 1
    d = _date(int(year) if year else now.year, m, day)
    return _date(now.year + 1, m, day) if d and not year and d < now.date() else d


def remind(seg: str, now: datetime) -> Remind | None:
    m = _REMIND.match(seg)
    if not m:
        return None
    due, repeat, rest = when(m[1], now)
    rest = re.sub(r"^(?:(?:to|about|that|of|for)\s+)+|\s+(?:on|at|in|by)$", "", rest, flags=re.I).strip()
    return Remind(rest[:1].upper() + rest[1:], due, repeat)


# ---------------------------------------------------------------- short replies, memory
YES = re.compile(r"^\W*(?:yes|yep|yeah|y|ok|okay|sure|confirm(?:ed)?|do\s+it|go\s+ahead|correct|right|proceed|haan|han|haa|ji|jee|theek(?:\s+hai)?|sahi|kar\s*do|ہاں|جی|हाँ|हां|जी)\b[\w\s,'|.-]{0,60}[.!]*$", re.I)
NO = re.compile(r"^\W*(?:no|nope|n|cancel|stop|don'?t|do\s+not|never\s*mind|leave\s+it|nahi|nahin|nai|mat|rehne\s+do|نہیں|नहीं)\b[\w\s,'.-]{0,60}[.!]*$", re.I)
KEEP = re.compile(r"^\W*(?:save|keep|store)\s+(?:it|this|that)?\s*(?:as\s+)?(?:a\s+)?note\b.*$", re.I)
PREFERENCE = re.compile(r"\bI\s+(?:\w+\s+)?(?:prefer|like|love|dislike|hate|want|need|don'?t\s+(?:like|want))\b|\bmy\s+(?:\w+\s+)?(?:preference|favou?rite|preferred)\b|\b(?:always|never)\s+(?:answer|reply|write|show|give|use|call|send|tell|explain)\b|\bcall\s+me\b|\bmujhe\b.*\bpasand\b", re.I)
PERSONAL = re.compile(r"\b(?:I|I'm|I am|my|me|mine|myself|mera|meri|mere|mujhe)\b", re.I)
ORGANIZATION = re.compile(r"\b(?:our|company|office|department|team|employees?|staff|manager|engineer|supervisor|salary|holiday|vendor|supplier|contract|customer|client|works?\s+(?:at|for|in))\b", re.I)
CATEGORIES = [("preference", PREFERENCE.pattern), ("employee", r"\b(?:employees?|staff|engineer|manager|technician|supervisor|works?\s+(?:at|for|in|as))\b"), ("team", r"\bteams?\b"), ("department", r"\bdepartments?\b"),
              ("project", r"\bprojects?\b"), ("contact", r"\b(?:phone|mobile|call|contact|whatsapp|e-?mail|\+?\d[\d\s-]{8,})\b"), ("contract", r"\b(?:contract|agreement|sla|licen[cs]e)\b"),
              ("maintenance", r"\b(?:generator|diesel|ups|battery|batteries|maintenance|repair|spare)\b"), ("instruction", r"\b(?:always|never|must|should|procedure|steps?)\b")]
ABOUT_ME = re.compile(r"\b(?:about\s+me|(?:what|which|how).{0,30}\b(?:do|did)\s+I\s+(?:\w+\s+)?(?:prefer|like|want)|my\s+(?:preferences?|favou?rites?|instructions)|I\s+prefer|mere?\s+bare)\b", re.I)
# Words that begin a request. A request that is not understood is asked about; it is never quietly kept as a note.
REQUEST = re.compile(POLITE + r"(?:create|make|set|assign|move|put|build|generate|prepare|send|open|close|start|stop|run|update|change|edit|modify|replace|organi[sz]e|arrange|sort|fix|solve|resolve|repair|analy[sz]e|compare|plan|schedule|"
                     r"write|draft|calculate|convert|translate|import|export|install|upgrade|connect|disconnect|link|group|add|register|do|let|give|get|bring|help|suggest|recommend|design|configure|test|verify|merge|split|copy|tag|label|mark|"
                     r"banao|bana\s*do|karo|kar\s*do|lagao|hatao|bhejo)\b|\b(?:banao|bana\s*do|karo|kar\s*do|kardo|laga\s*do|hata\s*do|bhej\s*do)\W*$", re.I)


def category(text: str) -> tuple[str, str]:
    """(scope, category) of something that is to be remembered."""
    c = next((k for k, r in CATEGORIES if re.search(r, text, re.I)), "")
    if c == "preference":
        return "personal", c
    if ORGANIZATION.search(text) or c in ("employee", "team", "department", "contract"):
        return "organization", c
    return ("personal" if PERSONAL.search(text) else "network"), c


# A person about its place in an organization: "founder of Uplinko Tech"
ROLE = re.compile(r"\b(?:(?:co-?)?founder|owner|ceo|cto|coo|director|manager|head|chief|president|partner|engineer|technician|admin(?:istrator)?|supervisor|consultant|malik|employee|intern|team\s*lead|lead)\b.{0,20}\b(?:of|at|in|for|from|with|ka|ki|ke)\b|\b(?:I|we)\s+(?:work|run|own|manage|founded|started|lead)\b|\b(?:my|our)\s+(?:company|organi[sz]ation|business|firm|team|job|role)\b", re.I)
# Somebody says who is there. That is a greeting, and nothing to sort
INTRODUCES = re.compile(r"^\W*(?:(?:it'?s|its|this\s+is)\s+(?:me|\w+\s+here)\b|main\s+\w+\s+(?:hoon|hun|bol)\b|\w+\s+here\b)[\w\s,.'-]{0,40}$", re.I)
ORGANIZATION_Q = re.compile(r"\b(?:my|our|mer[ai]|hamar[ai])\s+(?:own\s+)?(?:organi[sz]ation|company|business|firm)\b", re.I)


# ---------------------------------------------------------------- conversation
_HI = r"(?:hi+|hello+|hey+|hola|yo|good\s+(?:morning|afternoon|evening|night|day)|salam|slam|aoa|a\.o\.a|as+ala+m\S*(?:[\s-]+(?:o\s+|u\s+)?a?l[ae]i?kum\S*)?|w?alaikum\S*(?:\s+\S*sala+m)?|adaab|namaste|سلام|السلام\s*علیکم|नमस्ते|हाय|हैलो)"
_WHO = r"(?:[\s,]+(?:there|agent|uplinko|bro|bhai|dear|sir|friend|buddy|everyone|all|assistant|ji|jee))*"
_CARE = r"(?:how\s+are\s+(?:you|u)(?:\s+(?:doing|today))*|how(?:'s|\s+is)\s+(?:it\s+going|everything|your\s+day|life)|what'?s\s+up|wh?assup|kaise\s+ho|kese\s+ho|kya\s+ha+l\s*(?:hai|he|hain)?|aap\s+kaise\s+hain|kaisi?\s+ho|sab\s+theek)"
_ELSE = r"(?:thanks?(?:\s+(?:you|a\s+lot|so\s+much|bro))*|thank\s+you(?:\s+(?:so|very)\s+much)?|shukriya?|many\s+thanks|ok(?:ay)?|k|great|nice|cool|good(?:\s+job)?|well\s+done|perfect|wow|bye+|good\s*bye|see\s+you(?:\s+\w+)?|allah\s+hafiz|khuda\s+hafiz|" \
        r"(?:who|what)\s+are\s+you|what(?:'s|\s+is)\s+your\s+name|are\s+you\s+(?:there|real|human|an?\s+(?:ai|bot|robot|human))|i\s*(?:'m|\s+am)\s+(?:fine|good|ok|okay|tired|bored|happy|sad|back|here|well)|testing|test|tell\s+me\s+a\s+joke|nothing)"
TALK = re.compile(rf"^\W*(?:{_HI}{_WHO}\W*)?(?:(?:{_CARE}|{_ELSE}){_WHO}\W*)*$", re.I)      # greetings and small talk, and nothing else
HELP = re.compile(r"^\W*(?:help(?:\s+me)?|what\s+can\s+you\s+do(?:\s+for\s+me)?|how\s+do\s+i\s+use\s+(?:you|this)|show\s+(?:me\s+)?(?:some\s+)?examples)\W*$", re.I)
_LEAD_HI = re.compile(rf"^\W*{_HI}(?:\s+(?:there|agent|uplinko))*[\s,!.]+(?=\S)", re.I)


def talk(text: str) -> bool:
    return len(text) < 150 and (TALK.match(text) or INTRODUCES.match(text)) is not None


def without_greeting(text: str) -> str:
    """'Hi, create a group called KT' is an instruction."""
    return text if talk(text) else _LEAD_HI.sub("", text, count=1)


TOLD = re.compile(r"\bwhat\b.{0,40}\b(?:i|we)\b.{0,20}\b(?:t(?:ell|old)|sa(?:y|id)|ask(?:ed)?|give|gave|talk(?:ed)?|discuss(?:ed)?|save[d]?|store[d]?|mention(?:ed)?)\b|\bwhat\s+did\s+(?:i|we)\s+do\b|\b(?:did|have)\s+(?:i|we)\s+(?:tell|told|say|said|talk|ask|discuss|mention)|\b(?:our|my)\s+(?:last|previous|earlier)\s+(?:conversation|chat|instructions?|messages?)\b"
                  r"|\bma?in\s*e\b.{0,40}\b(?:bataya|kaha|bola|poocha|pucha)\b", re.I)


def period(text: str, now: datetime) -> tuple[datetime, datetime, str] | None:
    """The past time that a question names: from, to, and its name. "kal" means yesterday here, because the sentence is about the past."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    low = text.lower()
    if re.search(r"\bday\s+before\s+yesterday\b|\bparso[ny]?\b", low):
        return day - timedelta(days=2), day - timedelta(days=1), "the day before yesterday"
    if re.search(r"\byesterday\b|\bkal\b", low):
        return day - timedelta(days=1), day, "yesterday"
    if re.search(r"\btoday\b|\baaj\b|\bthis\s+(?:morning|afternoon|evening)\b", low):
        return day, now + timedelta(minutes=1), "today"
    if re.search(r"\blast\s+week\b", low):
        start = day - timedelta(days=now.weekday() + 7)
        return start, start + timedelta(days=7), "last week"
    if re.search(r"\bthis\s+week\b", low):
        return day - timedelta(days=now.weekday()), now + timedelta(minutes=1), "this week"
    if m := re.search(r"\blast\s+(\d{1,2})\s+days\b", low):
        return day - timedelta(days=int(m[1])), now + timedelta(minutes=1), f"in the last {m[1]} days"
    if m := re.search(rf"\b(?:on\s+|last\s+){_DAY}\b", low):
        n = (now.weekday() - [d.startswith(m[1]) for d in DAYS].index(True)) % 7 or 7
        return day - timedelta(days=n), day - timedelta(days=n - 1), f"on {(day - timedelta(days=n)):%A}"
    return None
