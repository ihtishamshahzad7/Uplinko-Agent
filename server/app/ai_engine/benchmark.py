"""Repeatable test of language models with the real prompts of this program: does the model understand instructions in English, Roman Urdu and
Urdu, take names and numbers correctly, plan several steps, ask when something is unclear, choose the right tool, and how fast is it.

It uses invented records only and changes nothing. Compare models with: sudo uplinko-agent benchmark --models qwen3:8b,qwen3:14b"""
import json
import statistics
import time
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from ..transmission.drafts import norm
from . import ollama, planner, tools

NOW = datetime(2026, 12, 28, 11, 0, tzinfo=ZoneInfo("Asia/Karachi"))   # a Monday; fixed, so that every run asks the same
CONTEXT = "Network: Core Network\nGroups: NOC (NW001), Field (FT02)\nSites: Lahore POP, Gujrat POP\nOrganizations: Khan Telecom\nDevices: Core-R1, Core-R2, SW-1, OLT-Gujrat, Edge-R4"


def step(tool: str, **want) -> Callable:
    """A step with this tool whose fields contain these values."""
    def ok(steps: list[planner.Step]) -> bool:
        return any(s.tool == tool and all((v is None or v == getattr(s, k)) if not isinstance(v, str) else norm(v) in norm(str(getattr(s, k))) for k, v in want.items()) for s in steps)
    return ok


def both(*checks: Callable) -> Callable:
    return lambda steps: all(c(steps) for c in checks)


def no(tool: str) -> Callable:
    return lambda steps: all(s.tool != tool for s in steps)


KT = both(step("create_group", name="KT", code="MSG009", description="TP Support", location="Sargodha"), no("remember"))
CASES: list[tuple[str, str, Callable]] = [
    ("English", "Create a group called KT | MSG009 | TP Support, location Sargodha, Pakistan.", KT),
    ("English", "I need a new site for us in Multan, call it Multan POP", step("create_site", name="Multan POP")),
    ("English", "Please keep an eye on Edge-R4 for me", step("start_monitoring", name="Edge-R4")),
    ("English", "SW-1 hangs off Core-R2, port 24 goes into ether7", step("connect")),
    ("English", "If Core-R1 dies we use Core-R2", step("set_backup", name="Core-R1", other="Core-R2")),
    ("English", "Get rid of the old group Field", step("delete", name="Field")),
    ("English", "The generator at Gujrat POP is serviced by Haji Electric every March", both(step("remember"), no("create_site"))),
    ("Roman Urdu", "KT naam ka group bana do, code MSG009, TP Support ke liye, Sargodha mein", KT),
    ("Roman Urdu", "mujhe chhoti aur seedhi reports pasand hain, yaad rakhna", step("remember", scope="personal", category="preference")),
    ("Roman Urdu", "SW-1 ko Gujrat POP wali site mein daal do", step("assign", name="SW-1", site="Gujrat")),
    ("Roman Urdu", "Core-R1 kyun band hai?", step("answer")),
    ("Roman Urdu", "Core-R1 ka backup Core-R2 hai", step("set_backup", name="Core-R1", other="Core-R2")),
    ("Roman Urdu", "OLT-Gujrat ki nigrani band karo", step("stop_monitoring", name="OLT-Gujrat")),
    ("Roman Urdu", "naya Cisco switch SW-9 add karo, address 10.20.0.9", step("save_device", name="SW-9", ip="10.20.0.9", device_type="switch")),
    ("Urdu", "سرگودھا میں KT نام کا ایک گروپ بناؤ، کوڈ MSG009، TP Support کے لیے", step("create_group", name="KT", code="MSG009")),
    ("Urdu", "کور راؤٹر Core-R1 کیوں بند ہے؟", step("answer")),
    ("Urdu", "یاد رکھنا کہ مجھے تفصیلی رپورٹ پسند ہے", step("remember", scope="personal")),
    ("Urdu", "SW-1 کو گروپ NOC میں ڈال دو", step("assign", name="SW-1", group="NOC")),
    ("Entities", "Add MikroTik router Tower-R7 at 172.16.40.7 in Lahore POP", step("save_device", name="Tower-R7", ip="172.16.40.7", vendor="mikrotik", site="Lahore")),
    ("Entities", "VLAN 340 is the CCTV of Noor Traders", step("save_vlan", vlan=340)),
    ("Entities", "Create an organization called Al-Madina Broadband, they are a reseller", step("create_organization", name="Al-Madina Broadband")),
    ("Entities", "Core-R1 sfp-sfpplus1 is connected to SW-1 port 48", step("connect", name="Core-R1", other="SW-1")),
    ("Planning", "Make a group Access with code AC1 and put SW-1 and OLT-Gujrat into it, then remind me tomorrow at 4 pm to check them", both(step("create_group", name="Access", code="AC1"), step("assign"), step("remind", when="2026-12-29T16:00"))),
    ("Planning", "Create site Sialkot POP in Sialkot. Add Huawei router SKT-R1 10.60.0.1 there. Then collect everything about it.", both(step("create_site", name="Sialkot POP"), step("save_device", name="SKT-R1", ip="10.60.0.1"), step("collect"))),
    ("Planning", "Remind me every Friday at 5 pm to test the generator", step("remind", when="T17:00", repeat="weekly")),
    ("Planning", "3 January ko subah 10 baje SSL certificate renew karne ka yaad dilana", step("remind", when="2027-01-03T10:00")),
    ("Conversation", "I had a really long day at the office", both(step("chat"), no("remember"))),
    ("Conversation", "yaar aaj bohat thak gaya hoon", both(step("chat"), no("remember"))),
    ("Asking", "Change it to the other one", step("ask")),
    ("Asking", "Add the new router", step("ask")),
    ("Asking", "Set up the thing we talked about for the customer", step("ask")),
]
FOLLOW = [("Follow-up", "Before, the person said: Create a site called Sahiwal POP\nYou answered: Created site Sahiwal POP", "Put Edge-R4 in it", step("assign", name="Edge-R4", site="Sahiwal")),
          ("Follow-up", "Before, the person said: Add router RWP-R2 at 10.70.0.2\nYou answered: What kind of device is RWP-R2: MikroTik, Cisco or Huawei?", "It is a MikroTik", step("save_device", name="RWP-R2", vendor="mikrotik"))]
TOOLS = [("Why is Core-R1 down?", {"diagnose", "get_device_status", "get_open_alerts", "get_device_card"}), ("Which devices are in the group NOC?", {"list_groups"}), ("Does the backup of customer Noor Traders work?", {"check_failover"}),
         ("Where did I say the spare router is?", {"search_information"}), ("How much traffic is on ether1 of SW-1?", {"get_interface_traffic", "get_interface_status"}), ("SW-1 ki details batao", {"get_device_card", "get_device_status"})]


def run(model: dict | None = None, say: Callable[[str], None] = print) -> dict:
    """model: a model of the settings; None = the order that the program uses."""
    original = ollama.config
    if model:
        ollama.config = lambda: {"models": [model], "embedding": ""}
    try:
        scores: dict[str, list[bool]] = {}
        times: list[float] = []

        def score(kind: str, text: str, fn: Callable[[], bool]) -> None:
            start = time.monotonic()
            try:
                ok, note = fn(), ""
            except ollama.AIError as e:
                ok, note = False, f" ({e})"
                if "not installed" in str(e) or "not running" in str(e):
                    raise
            times.append(time.monotonic() - start)
            scores.setdefault(kind, []).append(ok)
            say(f"  {'ok  ' if ok else 'MISS'} {times[-1]:6.1f} s  {kind}: {text[:90]}{note}")
        for kind, text, check in CASES:
            score(kind, text, lambda t=text, c=check: c(planner.propose(t, CONTEXT, "", NOW).steps))
        for kind, history, text, check in FOLLOW:
            score(kind, text, lambda t=text, c=check, h=history: c(planner.propose(t, CONTEXT, "", NOW, h).steps))
        long = CONTEXT + ", " + ", ".join(f"Tower-R{n}" for n in range(1, 500))
        score("Long context", "Watch Tower-R317 from now on (500 devices known)", lambda: step("start_monitoring", name="Tower-R317")(planner.propose("Watch Tower-R317 from now on", long, "", NOW).steps))
        for text, want in TOOLS:
            def first(t=text, w=want) -> bool:
                m = ollama.chat([{"role": "system", "content": "Answer questions about the network. Always call a tool first."}, {"role": "user", "content": t}], tools=tools.specs())
                return bool({c["function"]["name"] for c in m.get("tool_calls") or []} & w)
            score("Tool choice", text, first)
        total = [x for v in scores.values() for x in v]
        return {"passed": sum(total), "cases": len(total), "by_kind": {k: f"{sum(v)}/{len(v)}" for k, v in scores.items()}, "median_seconds": round(statistics.median(times), 1), "slowest_seconds": round(max(times), 1)}
    finally:
        ollama.config = original


def main(names: list[str]) -> int:
    out = {}
    base = ollama.config()["models"]
    for name in names or [""]:
        m = next((x for x in base if x["model"] == name), {**base[0], "model": name}) if name else None
        label = name or " > ".join(x["model"] for x in base)
        print(f"\n{label}")
        try:
            out[label] = run(m)
        except ollama.AIError as e:
            print(f"  {e}")
            return 1
    print("\nResult")
    for label, r in out.items():
        print(f"  {label}: {r['passed']} of {r['cases']} right, median {r['median_seconds']} s, slowest {r['slowest_seconds']} s")
        print("    " + ", ".join(f"{k} {v}" for k, v in r["by_kind"].items()))
    print(json.dumps(out, ensure_ascii=False))
    return 0
