"""Validate V2 state transitions (offline; not an authorization boundary)."""
import json
import re
import sys
from pathlib import Path

POLICY = json.loads(Path(__file__).with_name("POLICY.json").read_text(encoding="utf-8"))

def validate(s):
    if s.get("schema_version") != 2 or s.get("repository") != "andersonLuizFerreira/DoAide-Debloat":
        raise ValueError("schema/repository")
    if type(s.get("enabled")) is not bool or type(s.get("revision")) is not int or s["revision"] < 0:
        raise ValueError("enabled/revision")
    if s.get("stage") not in POLICY["roles"] or s.get("authorized_agent") != POLICY["roles"][s["stage"]]:
        raise ValueError("stage/agent")
    if type(s.get("correction_round")) is not int or not 0 <= s["correction_round"] <= 1:
        raise ValueError("correction budget")
    if not re.fullmatch(r"0[1-7]", s.get("active_spec", "")):
        raise ValueError("spec")
    if s["stage"] in ("PAUSED", "BLOCKED", "COMPLETED") and s["enabled"]:
        raise ValueError("terminal/pause must disable")
    if s["stage"] in ("AUDIT","VERIFICATION","MERGE_PENDING","MERGED") and not re.fullmatch(r"[0-9a-f]{40}", s.get("delivery_head") or ""):
        raise ValueError("delivery SHA")
    if s["stage"] in ("MERGE_PENDING","MERGED") and s.get("approved_head") != s.get("delivery_head"):
        raise ValueError("approval SHA")
    if s["stage"] in ("CORRECTION","VERIFICATION") and (s["correction_round"] != 1 or not s.get("review_ref")):
        raise ValueError("missing authorized correction")

def transition(old, new, actor):
    validate(old)
    validate(new)
    if new["revision"] != old["revision"] + 1:
        raise ValueError("revision")
    if actor != old["authorized_agent"] and actor != "OWNER":
        raise ValueError("actor")
    if actor == "OWNER" and new["stage"] == "PAUSED":
        return
    if not old["enabled"] and actor != "OWNER":
        raise ValueError("disabled")
    if new["stage"] not in POLICY["transitions"][old["stage"]]:
        raise ValueError("transition")
    if new["active_spec"] != old["active_spec"]:
        if old["stage"] != "MERGED" or new["stage"] != "IMPLEMENTATION" or int(new["active_spec"]) != int(old["active_spec"]) + 1 or new["correction_round"] != 0:
            raise ValueError("spec advancement")
    elif new["correction_round"] < old["correction_round"]:
        raise ValueError("budget reset")
    if new["stage"] == "CORRECTION" and old["stage"] == "AUDIT" and (old["correction_round"] != 0 or new["correction_round"] != 1):
        raise ValueError("second correction")
    if new["stage"] == "CORRECTION" and old["stage"] == "PAUSED" and old.get("resume_stage") != "CORRECTION":
        raise ValueError("no pending correction")
    if old["stage"] == "PAUSED" and new["stage"] not in ("BLOCKED", old.get("resume_stage")):
        raise ValueError("resume stage")

if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 1:
        validate(json.loads(Path(args[0]).read_text(encoding="utf-8")))
    elif len(args) == 3:
        transition(*(json.loads(Path(p).read_text(encoding="utf-8")) for p in args[:2]), args[2])
    else:
        raise SystemExit("usage: validate_state.py STATE | OLD NEW ACTOR")
    print("OK")
