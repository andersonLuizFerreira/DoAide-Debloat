#!/usr/bin/env python3
"""DoAide Debloat: reversible, agent-friendly debloating of Android phones and tablets over ADB.

    probe    what the device is, what owns Home/keyboard/phone/SMS, how many packages
    backup   snapshot package state and settings to backups/ (always before a change)
    plan     what would be disabled, grouped by reason; writes a plan file; changes nothing
    apply    disable the packages in a plan file; writes a record file for restore
    restore  undo a record file, or re-enable everything from a backup file
    check    report (and optionally fix) what a firmware update re-enabled
    lookup   what a package is, from the bundled profiles and the community (UAD) list
    connect  adb connect / pair helpers for Wi-Fi debugging
    parent   parent mode: make a parent's phone harder to scam (recipes/parent-mode.md)

Design rules the code enforces, not just documents:
  * nothing is ever uninstalled from the system image; `pm disable-user` is the default,
    `pm uninstall -k --user 0` is an opt-in fallback and is undone by `install-existing`
  * the current home screen, keyboard, phone, SMS and browser apps are never touched,
    nor anything matching data/never-disable.txt
  * only packages that are actually installed on the connected device are acted on
  * every change is written to a record file before the next one is made

Stdlib only, Python 3.9+.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import uadlist  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DATA_DIR = REPO / "data"
PROFILES_DIR = DATA_DIR / "profiles"
NEVER_FILE = DATA_DIR / "never-disable.txt"
BACKUP_DIR = Path(os.environ.get("DOAIDE_DEBLOAT_HOME", str(REPO / "backups")))

USER = "0"
PLAN_SCHEMA = "doaide-debloat-plan"
PLAN_VERSION = 3
SERIAL_HASH_RE = re.compile(r"^[0-9a-f]{12}$")
CATEGORIES = ("ads", "telemetry", "junk", "ask")
ACTIVE_CATEGORIES = ("ads", "telemetry", "junk")
HOME_INTENT = "-a android.intent.action.MAIN -c android.intent.category.HOME"
ROLES = {
    "android.app.role.HOME": "home screen",
    "android.app.role.DIALER": "phone app",
    "android.app.role.SMS": "messaging app",
    "android.app.role.BROWSER": "default browser",
    "android.app.role.EMERGENCY": "emergency app",
}
PROPS = (
    "ro.product.manufacturer",
    "ro.product.brand",
    "ro.product.model",
    "ro.product.device",
    "ro.product.name",
    "ro.build.version.release",
    "ro.build.version.sdk",
    "ro.build.display.id",
)
OEM_ALIASES = {
    "samsung": "samsung",
    "xiaomi": "xiaomi",
    "redmi": "xiaomi",
    "poco": "xiaomi",
    "oppo": "oppo",
    "oneplus": "oppo",
    "realme": "oppo",
    "vivo": "vivo",
    "iqoo": "vivo",
    "motorola": "motorola",
    "google": "google",
    "amazon": "amazon",
}

Runner = Callable[[Sequence[str]], Tuple[int, str]]


class AdbError(RuntimeError):
    pass


class PlanError(RuntimeError):
    pass


# --------------------------------------------------------------------------- adb


class Adb:
    """Thin wrapper over the adb binary. `runner` is injectable for tests."""

    def __init__(self, serial: Optional[str] = None, runner: Optional[Runner] = None,
                 adb_path: Optional[str] = None) -> None:
        self.serial = serial
        self.adb_path = adb_path or shutil.which("adb") or "adb"
        self._runner = runner or self._subprocess_runner

    def _subprocess_runner(self, args: Sequence[str]) -> Tuple[int, str]:
        try:
            proc = subprocess.run([self.adb_path, *args], capture_output=True, text=True,
                                  timeout=180, errors="replace")
        except FileNotFoundError:
            raise AdbError(
                "adb was not found. Install Android platform-tools: macOS `brew install "
                "android-platform-tools`, Windows `winget install Google.PlatformTools`, "
                "Debian/Ubuntu `sudo apt install adb`; or pass --adb /path/to/adb."
            ) from None
        except subprocess.TimeoutExpired:
            raise AdbError(f"adb timed out: {' '.join(args)}") from None
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def run(self, *args: str, check: bool = True) -> str:
        rc, out = self.run_result(*args)
        if check and rc != 0:
            raise AdbError(f"adb {' '.join(args)} failed (rc={rc}): {out.strip()}")
        return out

    def run_result(self, *args: str) -> Tuple[int, str]:
        """Run adb while preserving its status for probes that must distinguish errors."""
        full: List[str] = []
        if self.serial:
            full += ["-s", self.serial]
        full += list(args)
        rc, out = self._runner(full)
        out = out.replace("\r\n", "\n").replace("\r", "\n")
        return rc, out

    def shell(self, cmd: str, check: bool = True) -> str:
        return self.run("shell", cmd, check=check)

    def shell_result(self, cmd: str) -> Tuple[int, str]:
        return self.run_result("shell", cmd)

    def devices(self) -> List[Dict[str, str]]:
        out = self.run("devices", "-l")
        found: List[Dict[str, str]] = []
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices") or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            dev = {"serial": parts[0], "state": parts[1]}
            for extra in parts[2:]:
                if ":" in extra:
                    key, val = extra.split(":", 1)
                    dev[key] = val
            found.append(dev)
        return found


def select_device(adb: Adb) -> str:
    devices = adb.devices()
    if adb.serial:
        for dev in devices:
            if dev["serial"] == adb.serial:
                _assert_ready(dev)
                return adb.serial
        raise AdbError(f"device {adb.serial} is not connected; `adb devices -l` shows: {devices}")
    if not devices:
        raise AdbError(
            "no device is connected. Enable USB debugging on the phone (Settings > About > tap "
            "Build number 7 times > Developer options > USB debugging), plug it in and accept the "
            "'Allow USB debugging?' prompt. For Wi-Fi see recipes/android-phone.md."
        )
    if len(devices) > 1:
        listing = ", ".join(f"{d['serial']} ({d['state']})" for d in devices)
        raise AdbError(
            f"more than one device is connected; pass --serial. Connected: {listing}. "
            "A phone on Wi-Fi debugging is often listed twice (ip:port and an adb-...._adb-tls-connect "
            "name): that is one device, use --serial <ip:port>."
        )
    _assert_ready(devices[0])
    adb.serial = devices[0]["serial"]
    return adb.serial


def _assert_ready(dev: Dict[str, str]) -> None:
    if dev["state"] == "unauthorized":
        raise AdbError("the device is connected but unauthorized: accept 'Allow USB debugging?' on "
                       "its screen (tick 'Always allow'), then run again")
    if dev["state"] != "device":
        raise AdbError(f"the device is in state '{dev['state']}', not ready for adb")


# --------------------------------------------------------------------------- device state


@dataclass
class DeviceState:
    serial_hash: str
    props: Dict[str, str]
    packages: Set[str]            # installed for user 0, enabled or disabled
    disabled: Set[str]            # subset of packages
    uninstalled: Set[str]         # user-uninstalled (still on the system image)
    third_party: Set[str]
    home: Optional[str]
    ime: Optional[str]
    roles: Dict[str, List[str]]
    unresolved: Dict[str, str]

    @property
    def oem(self) -> str:
        return detect_oem(self.props)

    def summary(self) -> Dict[str, object]:
        return {
            "serial_hash": self.serial_hash,
            "manufacturer": self.props.get("ro.product.manufacturer", ""),
            "brand": self.props.get("ro.product.brand", ""),
            "model": self.props.get("ro.product.model", ""),
            "device": self.props.get("ro.product.device", ""),
            "android": self.props.get("ro.build.version.release", ""),
            "sdk": self.props.get("ro.build.version.sdk", ""),
            "build": self.props.get("ro.build.display.id", ""),
            "oem_profile": self.oem,
            "packages": len(self.packages),
            "disabled": len(self.disabled),
            "user_uninstalled": len(self.uninstalled),
            "third_party": len(self.third_party),
            "home": self.home,
            "keyboard": self.ime,
            "roles": self.roles,
            "unresolved": self.unresolved,
        }


def detect_oem(props: Dict[str, str]) -> str:
    for key in ("ro.product.manufacturer", "ro.product.brand"):
        value = props.get(key, "").strip().lower()
        if value in OEM_ALIASES:
            return OEM_ALIASES[value]
        for alias, oem in OEM_ALIASES.items():
            if alias in value:
                return oem
    return "other"


def parse_getprop(out: str) -> Dict[str, str]:
    props: Dict[str, str] = {}
    for match in re.finditer(r"^\[([^\]]+)\]: \[(.*)\]$", out, re.M):
        props[match.group(1)] = match.group(2)
    return props


def parse_package_list(out: str) -> Set[str]:
    pkgs: Set[str] = set()
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            pkgs.add(line[len("package:"):].strip())
    return pkgs


def installed_package(value: str, packages: Set[str], *, component_required: bool = False) -> Optional[str]:
    """Return an installed package only when the complete source value is valid.

    `settings` may report either a package or a flattened component. Home and IME
    resolution, however, must report a component. Do not split a value before
    validating it: an installed package prefix must not make a malformed component
    look trustworthy.
    """
    value = value.strip()
    component = COMPONENT_RE.fullmatch(value)
    if component:
        package = component.group("package")
        return package if package in packages else None
    if not component_required and PACKAGE_RE.fullmatch(value) and value in packages:
        return value
    return None


def response_error(rc: int, out: str) -> Optional[str]:
    """Describe shell failures without mistaking their words for package names."""
    text = out.strip()
    lower = text.lower()
    markers = ("error", "exception", "not found", "unknown command", "can't find service",
               "cannot find service", "permission denial")
    if rc != 0:
        return text or f"command failed with status {rc}"
    # Package identifiers are data, not diagnostics.  In particular, a valid
    # holder such as ``com.example.errorfree`` must survive an old, divergent
    # settings fallback.  Recognize complete package/component responses before
    # looking for diagnostic words embedded in their names; installation is
    # still checked by the caller.
    tokens = [token for token in re.split(r"[;\s]+", text) if token]
    if (COMPONENT_RE.fullmatch(text)
            or (tokens and all(PACKAGE_RE.fullmatch(token) for token in tokens))):
        return None
    # ``resolve-activity --brief`` prefixes its component with descriptive
    # metadata on some releases. That metadata and a complete component are
    # data, even when the installed package happens to contain "error" or
    # "exception". Do not hide an actual diagnostic mixed in with the response.
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and all(line.lower().startswith("priority=") or COMPONENT_RE.fullmatch(line)
                     for line in lines):
        return None
    if any(marker in lower for marker in markers):
        return text
    return None


def essential_probe_errors(state: DeviceState) -> Dict[str, str]:
    essential = {"home", "ime", "role:android.app.role.DIALER", "role:android.app.role.SMS"}
    return {key: reason for key, reason in state.unresolved.items() if key in essential}


def require_complete_protection(state: DeviceState) -> None:
    errors = essential_probe_errors(state)
    if errors:
        details = "; ".join(f"{key}: {reason}" for key, reason in sorted(errors.items()))
        raise PlanError(f"essential device protection state is incomplete; refusing changes: {details}")


def probe_device(adb: Adb) -> DeviceState:
    serial = select_device(adb)
    props_all = parse_getprop(adb.shell("getprop"))
    props = {p: props_all.get(p, "") for p in PROPS}
    for p in PROPS:
        if not props[p]:
            props[p] = adb.shell(f"getprop {p}", check=False).strip()
    packages = parse_package_list(adb.shell("pm list packages"))
    disabled = parse_package_list(adb.shell("pm list packages -d")) & packages
    with_uninstalled = parse_package_list(adb.shell("pm list packages -u", check=False))
    uninstalled = with_uninstalled - packages
    third_party = parse_package_list(adb.shell("pm list packages -3", check=False)) & packages

    unresolved: Dict[str, str] = {}

    home = None
    rc, out = adb.shell_result(f"cmd package resolve-activity --brief {HOME_INTENT}")
    error = response_error(rc, out)
    if error:
        unresolved["home"] = error
    else:
        # Metadata from ``resolve-activity --brief`` has no slash, whereas a
        # flattened component always does. Do not classify a component by its
        # package prefix: ``priority.example.launcher/.Launcher`` is valid.
        candidates = [line.strip() for line in out.splitlines() if "/" in line]
        homes = [installed_package(candidate, packages, component_required=True)
                 for candidate in candidates]
        installed_homes = {candidate for candidate in homes if candidate}
        if homes and all(homes) and len(installed_homes) == 1:
            home = installed_homes.pop()
        elif len(installed_homes) > 1:
            unresolved["home"] = "multiple conflicting installed home packages in response"
        else:
            unresolved["home"] = "no valid installed home package in response"

    ime = None
    rc, out = adb.shell_result("settings get secure default_input_method")
    error = response_error(rc, out)
    if error:
        unresolved["ime"] = error
    else:
        ime = installed_package(out.strip(), packages, component_required=True)
        if not ime:
            unresolved["ime"] = "no valid installed input method in response"

    roles: Dict[str, List[str]] = {}
    for role in ROLES:
        rc, out = adb.shell_result(f"cmd role get-role-holders {role}")
        out = out.strip()
        error = response_error(rc, out)
        # Even a diagnostic response can contain an installed holder before the
        # diagnostic.  Keep that evidence protected: the diagnostic makes the
        # read incomplete, but it must not let a later settings fallback replace
        # a holder that was actually reported.
        tokens = [h for h in re.split(r"[;\s]+", out) if h]
        holders = [h for h in tokens if PACKAGE_RE.fullmatch(h) and h in packages]
        if error:
            if holders:
                roles[role] = holders
            unresolved[f"role:{role}"] = error
            continue
        if not out:
            roles[role] = []
            continue
        if out.lower() == "unknown":
            # Unlike a blank successful response, this placeholder says the
            # source cannot tell us whether a holder exists. Let Android 10's
            # legacy setting provide evidence; otherwise fail closed.
            unresolved[f"role:{role}"] = "role response was unknown"
            continue
        if not tokens:
            unresolved[f"role:{role}"] = "role response contained separators but no package tokens"
            continue
        if len(holders) != len(tokens):
            # Keep every holder we could prove.  A partial answer must still
            # protect those packages while its unresolved marker prevents an
            # apply from treating the list as complete.
            if holders:
                roles[role] = holders
            unresolved[f"role:{role}"] = "role response contained a non-installed or invalid package"
            continue
        roles[role] = holders

    # Android 10 and older may lack get-role-holders. These settings are compatible fallbacks.
    for role, setting in (("android.app.role.SMS", "sms_default_application"),
                          ("android.app.role.DIALER", "dialer_default_application")):
        # A successful role query is authoritative even when it confirms no holder.
        # Only fall back when the role query itself was unavailable or invalid.
        role_key = f"role:{role}"
        if role in roles and role_key not in unresolved:
            unresolved.pop(f"role:{role}", None)
            continue
        partial_holders = roles.get(role, [])
        rc, out = adb.shell_result(f"settings get secure {setting}")
        error = response_error(rc, out)
        if error:
            unresolved[role_key] = error
            continue
        value = out.strip()
        if not value or value.lower() == "null":
            unresolved[role_key] = "fallback did not identify a holder"
            continue
        pkg = installed_package(value, packages)
        if pkg:
            if partial_holders:
                # The fallback cannot prove that a malformed role response did
                # not omit another holder.  In particular, never replace a
                # known holder with a divergent legacy setting.
                unresolved[role_key] = (
                    "partial role response conflicts with fallback"
                    if pkg not in partial_holders else
                    "partial role response prevents confirming complete holders"
                )
            else:
                roles[role] = [pkg]
                unresolved.pop(role_key, None)
        else:
            unresolved[role_key] = "fallback returned a non-installed or invalid package"

    return DeviceState(
        serial_hash=hashlib.sha256(serial.encode()).hexdigest()[:12],
        props=props, packages=packages, disabled=disabled, uninstalled=uninstalled,
        third_party=third_party, home=home, ime=ime, roles=roles, unresolved=unresolved,
    )


# --------------------------------------------------------------------------- lists


@dataclass
class Entry:
    package: str
    category: str
    note: str
    source: str


PACKAGE_RE = re.compile(r"[A-Za-z0-9_.]+")
COMPONENT_RE = re.compile(
    r"(?P<package>[A-Za-z0-9_.]+)/"
    r"(?:\.[A-Za-z0-9_$]+(?:\.[A-Za-z0-9_$]+)*|[A-Za-z0-9_$]+(?:\.[A-Za-z0-9_$]+)+)"
)
PATTERN_RE = re.compile(r"[A-Za-z0-9_.*?]+")


def parse_list(text: str, source: str) -> List[Entry]:
    entries: List[Entry] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("|")]
        pkg = parts[0]
        category = parts[1] if len(parts) > 1 and parts[1] else "junk"
        note = parts[2] if len(parts) > 2 else ""
        if not PACKAGE_RE.fullmatch(pkg):
            raise ValueError(f"{source}:{lineno}: '{pkg}' is not a package name")
        if category not in CATEGORIES:
            raise ValueError(f"{source}:{lineno}: unknown category '{category}' "
                             f"(expected one of {', '.join(CATEGORIES)})")
        entries.append(Entry(pkg, category, note, source))
    return entries


def parse_patterns(text: str, source: str) -> List[str]:
    patterns: List[str] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern = line.split("|", 1)[0].strip()
        if not PATTERN_RE.fullmatch(pattern):
            raise ValueError(f"{source}:{lineno}: '{pattern}' is not a package pattern")
        patterns.append(pattern)
    return patterns


def load_never(path: Path = NEVER_FILE) -> List[str]:
    return parse_patterns(path.read_text(encoding="utf-8"), str(path))


def profile_files(oem: str, profiles_dir: Path = PROFILES_DIR) -> List[Path]:
    files = [profiles_dir / "generic.txt"]
    oem_file = profiles_dir / f"{oem}.txt"
    if oem != "other" and oem_file.exists():
        files.append(oem_file)
    return [f for f in files if f.exists()]


def load_entries(files: Iterable[Path]) -> List[Entry]:
    entries: List[Entry] = []
    for path in files:
        entries.extend(parse_list(path.read_text(encoding="utf-8"), path.name))
    return entries


def load_all_entries(profiles_dir: Path = PROFILES_DIR) -> List[Entry]:
    return load_entries(sorted(profiles_dir.glob("*.txt")))


def matches_never(package: str, patterns: Sequence[str]) -> Optional[str]:
    for pattern in patterns:
        if fnmatch.fnmatchcase(package, pattern):
            return pattern
    return None


def protected_packages(state: DeviceState, never_patterns: Sequence[str]) -> Dict[str, str]:
    """Package -> reason it must not be touched. Computed live from the device."""
    protected: Dict[str, str] = {}
    for pkg in state.packages | state.disabled:
        pattern = matches_never(pkg, never_patterns)
        if pattern:
            protected[pkg] = f"never-disable list ({pattern})"
    if state.home:
        protected[state.home] = "current home screen"
    if state.ime:
        protected[state.ime] = "current keyboard"
    for role, holders in state.roles.items():
        for holder in holders:
            protected.setdefault(holder, f"current {ROLES.get(role, role)}")
    return protected


def package_set_hash(packages: Iterable[str]) -> str:
    """Stable inventory binding for a plan; it is integrity, not authentication."""
    payload = "\n".join(sorted(packages)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def require_valid_package(package: object, context: str = "package") -> str:
    if not isinstance(package, str) or not PACKAGE_RE.fullmatch(package):
        raise PlanError(f"invalid {context}; refusing to construct an adb command")
    return package


def require_plan_binding(plan: "Plan", state: DeviceState) -> None:
    """Refuse stale, incomplete, or hand-shaped plans before a mutation."""
    serial_hash = plan.device.get("serial_hash")
    if not isinstance(serial_hash, str) or not SERIAL_HASH_RE.fullmatch(serial_hash):
        raise PlanError("plan has no valid device hash; make a new plan")
    if serial_hash != state.serial_hash:
        raise PlanError("this plan was made for a different device; make a new plan")
    for key in ("ro.build.display.id", "ro.build.version.sdk"):
        expected = plan.device.get("firmware", {}).get(key) if isinstance(plan.device.get("firmware"), dict) else None
        actual = state.props.get(key, "")
        if not isinstance(expected, str) or not expected or expected != actual:
            raise PlanError("plan firmware identity does not match the connected device")
    eligible = plan.device.get("eligible_hash")
    if not isinstance(eligible, str) or eligible != package_set_hash(state.packages):
        raise PlanError("plan eligible package set does not match the connected device")
    for item in plan.items:
        require_valid_package(item.package, "plan package")


def plan_policy(plan: "Plan") -> Dict[str, object]:
    """Return the small, reproducible selection input stored with a plan."""
    policy = plan.policy
    if not isinstance(policy, dict):
        raise PlanError("plan has no valid selection policy")
    for key in ("keep", "remove"):
        values = policy.get(key)
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise PlanError("plan has invalid selection policy")
        for value in values:
            require_valid_package(value, f"plan policy {key}")
    broad = policy.get("broad")
    if broad not in (None, "oem", "all"):
        raise PlanError("plan has invalid selection policy")
    return policy


def require_profile(state: DeviceState, oem: str, profiles: Sequence[str]) -> List[str]:
    if not any(state.props.get(k, "").strip() for k in ("ro.product.manufacturer", "ro.product.brand")):
        raise PlanError("device OEM identification unavailable")
    if state.oem != oem:
        raise PlanError("device OEM profile changed")
    current = [path.name for path in profile_files(state.oem)]
    if current != profiles:
        raise PlanError("device profiles changed")
    return current


def require_plan_selection(plan: "Plan", state: DeviceState) -> None:
    """Rebuild a plan locally so a hand-edited item cannot reach ADB."""
    expected_profiles = require_profile(state, plan.oem, plan.profiles)
    policy = plan_policy(plan)
    broad = policy["broad"]
    # Never fetch a changing community list while authorizing a mutation.  A
    # broad plan without a locally available list fails closed on comparison.
    # The cached community metadata is part of the conservative local policy,
    # not an optional broad-selection add-on.  It is read offline only.
    uad = uadlist.load(offline=True)
    rebuilt = build_plan(state, load_entries(profile_files(state.oem)), load_never(),
                         keep=policy["keep"], remove=policy["remove"], broad=broad,
                         uad=uad, profiles=expected_profiles)
    actual = [(item.package, item.category, item.note, item.source) for item in plan.items]
    expected = [(item.package, item.category, item.note, item.source) for item in rebuilt.items]
    if actual != expected:
        raise PlanError("plan selection no longer matches the local conservative policy")


def require_live_plan_target(plan: "Plan", state: DeviceState, package: str) -> None:
    """Authorize one pending write from the immediately preceding device read.

    A batch may already have disabled earlier items, so rebuilding the entire
    plan cannot be compared byte-for-byte here.  Rebuild it nevertheless and
    require that the *still enabled* target remains eligible under the current
    protections and local metadata.
    """
    require_complete_protection(state)
    require_plan_binding(plan, state)
    require_profile(state, plan.oem, plan.profiles)
    policy = plan_policy(plan)
    rebuilt = build_plan(state, load_entries(profile_files(state.oem)), load_never(),
                         keep=policy["keep"], remove=policy["remove"],
                         broad=policy["broad"], uad=uadlist.load(offline=True),
                         profiles=[path.name for path in profile_files(state.oem)])
    if package not in rebuilt.packages():
        raise PlanError(f"{package} is no longer eligible under the live conservative policy")


# --------------------------------------------------------------------------- plan


@dataclass
class PlanItem:
    package: str
    category: str
    note: str
    source: str
    uad_removal: str = ""
    uad_description: str = ""


@dataclass
class Plan:
    created: str
    device: Dict[str, object]
    oem: str
    profiles: List[str]
    protected: Dict[str, str]
    items: List[PlanItem]
    questions: List[Dict[str, str]]
    warnings: List[str]
    skipped: Dict[str, List[str]]
    policy: Dict[str, object] = field(default_factory=dict)

    def packages(self) -> List[str]:
        return [item.package for item in self.items]


def build_plan(state: DeviceState, entries: Sequence[Entry], never_patterns: Sequence[str],
               keep: Iterable[str] = (), remove: Iterable[str] = (), broad: Optional[str] = None,
               uad: Optional[Dict[str, dict]] = None, profiles: Sequence[str] = ()) -> Plan:
    keep_set = {require_valid_package(pkg, "--keep package") for pkg in keep}
    remove_set = {require_valid_package(pkg, "--remove package") for pkg in remove}
    if broad and state.oem == "motorola":
        raise PlanError("--broad is not permitted by the conservative Motorola policy")
    protected = protected_packages(state, never_patterns)
    profile_entries = {entry.package: entry for entry in entries}
    skipped: Dict[str, List[str]] = {"not_installed": [], "protected": [], "kept": [],
                                     "already_disabled": []}
    items: Dict[str, PlanItem] = {}
    questions: List[Dict[str, str]] = []
    warnings: List[str] = []

    def eligible(pkg: str, bucket_on_fail: bool = True) -> bool:
        if pkg not in state.packages:
            if bucket_on_fail:
                skipped["not_installed"].append(pkg)
            return False
        if pkg in protected:
            skipped["protected"].append(pkg)
            return False
        if pkg in keep_set:
            skipped["kept"].append(pkg)
            return False
        if pkg in state.disabled:
            skipped["already_disabled"].append(pkg)
            return False
        return True

    for entry in entries:
        if entry.package in items:
            continue
        if not eligible(entry.package):
            continue
        if entry.category == "ask" and entry.package not in remove_set:
            questions.append({"package": entry.package, "note": entry.note, "source": entry.source})
            continue
        items[entry.package] = PlanItem(entry.package, entry.category, entry.note, entry.source)

    for pkg in sorted(remove_set):
        if pkg in items:
            continue
        if pkg not in state.packages:
            warnings.append(f"--remove {pkg}: not installed on this device, ignored")
            continue
        if pkg in protected:
            raise PlanError(f"--remove {pkg} refused: {protected[pkg]}")
        if pkg in keep_set:
            skipped["kept"].append(pkg)
            continue
        if pkg in state.disabled:
            skipped["already_disabled"].append(pkg)
            continue
        # An owner can answer an existing question, but cannot turn an
        # otherwise unclassified installed package into a disable candidate.
        entry = profile_entries.get(pkg)
        if entry is None:
            raise PlanError(f"--remove {pkg} refused: package is not classified by the local profile")
        items[pkg] = PlanItem(pkg, entry.category, entry.note, entry.source)

    if broad:
        if not uad:
            warnings.append("--broad requested but the community (UAD) list is unavailable; "
                            "only the bundled profiles were used")
        else:
            allowed = {"Oem", "Misc", "Carrier"} if broad == "oem" else {"Oem", "Misc", "Carrier",
                                                                            "Google", "Aosp"}
            for pkg in sorted(state.packages):
                if pkg in items or pkg in protected or pkg in keep_set or pkg in state.disabled:
                    continue
                meta = uadlist.info(uad, pkg)
                if not meta or meta["removal"] != "Recommended" or meta["list"] not in allowed:
                    continue
                items[pkg] = PlanItem(pkg, "community", uadlist.first_line(meta["description"]),
                                      "uad")

    dependency_order = dependency_safe_order(
        state, [item.package for item in sorted(items.values(), key=lambda i: (i.category, i.package))], uad)
    for item in items.values():
        meta = uadlist.info(uad, item.package)
        if state.oem == "motorola" and not uadlist.has_complete_safety_metadata(uad, item.package):
            raise PlanError(f"{item.package} has no complete local dependency evidence; refusing selection")
        if not meta:
            continue
        item.uad_removal = meta["removal"]
        item.uad_description = uadlist.first_line(meta["description"])
        if meta["removal"] in ("Unsafe", "Expert"):
            raise PlanError(f"{item.package} is marked {meta['removal']} by the community list")

    for pkg in items:
        if pkg in protected:  # belt and braces: the plan can never contain a protected package
            raise PlanError(f"internal error: protected package {pkg} reached the plan")

    return Plan(
        created=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        device={**state.summary(),
                "firmware": {key: state.props.get(key, "") for key in
                             ("ro.build.display.id", "ro.build.version.sdk")},
                "eligible_hash": package_set_hash(state.packages)},
        oem=state.oem,
        profiles=list(profiles) or [path.name for path in profile_files(state.oem)],
        protected=protected,
        items=[items[package] for package in dependency_order],
        questions=questions,
        warnings=warnings,
        skipped=skipped,
        policy={"keep": sorted(keep_set), "remove": sorted(remove_set), "broad": broad},
    )


def _require_effective_dependencies(state: DeviceState, targets: Set[str],
                                    uad: Optional[Dict[str, dict]]) -> None:
    """Reject a batch that would leave an enabled installed dependent behind."""
    for package in targets:
        if state.oem == "motorola" and not uadlist.has_complete_safety_metadata(uad, package):
            raise PlanError(f"{package} has no complete local dependency evidence; refusing selection")
        meta = uadlist.info(uad, package)
        if not meta:
            continue
        for needer in meta["neededBy"]:
            if needer in state.packages and needer not in state.disabled and needer not in targets:
                raise PlanError(f"{package} is needed by enabled package {needer}")


def dependency_safe_order(state: DeviceState, targets: Sequence[str],
                          uad: Optional[Dict[str, dict]]) -> List[str]:
    """Put dependents before dependencies, rejecting cycles fail-closed."""
    target_set = set(targets)
    _require_effective_dependencies(state, target_set, uad)
    ordered: List[str] = []
    visiting: Set[str] = set()
    visited: Set[str] = set()

    def visit(package: str) -> None:
        if package in visited:
            return
        if package in visiting:
            raise PlanError("dependency cycle in selected batch; refusing selection")
        visiting.add(package)
        meta = uadlist.info(uad, package)
        for dependent in sorted(meta["neededBy"] if meta else []):
            if dependent in target_set and dependent in state.packages and dependent not in state.disabled:
                visit(dependent)
        visiting.remove(package)
        visited.add(package)
        ordered.append(package)

    for package in targets:
        visit(package)
    return ordered


def plan_to_dict(plan: Plan) -> Dict[str, object]:
    data = asdict(plan)
    data["schema"] = PLAN_SCHEMA
    data["version"] = PLAN_VERSION
    return data


def plan_from_dict(data: Dict[str, object]) -> Plan:
    if not isinstance(data, dict) or data.get("schema") != PLAN_SCHEMA or data.get("version") != PLAN_VERSION:
        raise PlanError("unsupported or missing plan schema/version")
    raw_items = data.get("items")
    raw_device = data.get("device")
    if not isinstance(raw_items, list) or not isinstance(raw_device, dict):
        raise PlanError("plan has invalid items or device data")
    items: List[PlanItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise PlanError("plan item is not an object")
        package = require_valid_package(raw.get("package"), "plan package")
        category, note, source = raw.get("category"), raw.get("note"), raw.get("source")
        if not all(isinstance(value, str) for value in (category, note, source)):
            raise PlanError("plan item has invalid text fields")
        items.append(PlanItem(package, category, note, source,
                              str(raw.get("uad_removal", "")), str(raw.get("uad_description", ""))))
    policy = data.get("policy")
    if not isinstance(policy, dict):
        raise PlanError("plan has invalid selection policy")
    return Plan(
        created=str(data.get("created", "")),
        device=dict(raw_device),
        oem=str(data.get("oem", "")),
        profiles=list(data.get("profiles", [])),  # type: ignore[arg-type]
        protected=dict(data.get("protected", {})),  # type: ignore[arg-type]
        items=items,
        questions=list(data.get("questions", [])),  # type: ignore[arg-type]
        warnings=list(data.get("warnings", [])),  # type: ignore[arg-type]
        skipped=dict(data.get("skipped", {})),  # type: ignore[arg-type]
        policy=dict(policy),
    )


# --------------------------------------------------------------------------- apply / restore


@dataclass
class Action:
    package: str
    method: str          # "disable" or "uninstall-user"
    ok: bool
    output: str
    # `ok` records an observed mutation.  It is deliberately separate from
    # `changed`/`diverged`: a vendor can change a package while printing a
    # refusal, or print success while leaving it enabled.
    changed: Optional[bool] = None
    diverged: bool = False


@dataclass
class Record:
    created: str
    device: Dict[str, object]
    plan_file: str
    allow_uninstall: bool
    actions: List[Action] = field(default_factory=list)


def disable_package(adb: Adb, pkg: str, allow_uninstall: bool = False) -> Action:
    # Success is judged on the text, never the exit code: ColorOS/OxygenOS answers a refusal with
    # "Package X new state: default" and exit 0; Samsung with a SecurityException and exit 0.
    require_valid_package(pkg)
    if allow_uninstall:
        raise PlanError("user uninstall is disabled by the conservative policy")
    out = adb.shell(f"pm disable-user --user {USER} {pkg}", check=False)
    if "new state: disabled" in out:
        # Output is only a hint.  The caller also probes the package state
        # before recording a successful mutation.
        return Action(pkg, "disable", True, out.strip())
    return Action(pkg, "disable", False, out.strip())


def apply_plan(adb: Adb, plan: Plan, state: DeviceState, plan_file: str, allow_uninstall: bool,
               record_path: Path, progress: Optional[Callable[[Action], None]] = None) -> Record:
    record = Record(created=time.strftime("%Y-%m-%dT%H:%M:%S%z"), device=state.summary(),
                    plan_file=plan_file, allow_uninstall=allow_uninstall)
    if allow_uninstall:
        raise PlanError("user uninstall is disabled by the conservative policy")
    require_complete_protection(state)
    require_plan_binding(plan, state)
    require_plan_selection(plan, state)
    dependency_metadata = uadlist.load(offline=True)
    write_json(record_path, record_to_dict(record))
    for item in plan.items:
        pkg = item.package
        # Nothing read before this point authorizes a write.  A launcher or an
        # unresolved essential role that appears while the owner is deciding
        # must stop this batch before its next command.
        try:
            live_state = probe_device(adb)
            require_live_plan_target(plan, live_state, pkg)
            live_protected = protected_packages(live_state, load_never())
            if pkg in live_protected or pkg not in live_state.packages or pkg in live_state.disabled:
                raise PlanError(f"device state changed before {pkg}; refusing remaining changes")
        except (AdbError, PlanError):
            if not record.actions:
                raise
            record.actions.append(Action(pkg, "disable", False, "live validation failed", False, True))
            write_json(record_path, record_to_dict(record))
            break
        # A prior dependent may have refused the disable.  Do not then disable
        # its dependency merely because both packages were in the original plan.
        try:
            _require_effective_dependencies(live_state, {pkg}, dependency_metadata)
        except PlanError as exc:
            action = Action(pkg, "disable", False, str(exc), False, True)
            record.actions.append(action)
            write_json(record_path, record_to_dict(record))
            if progress:
                progress(action)
            break
        reported = disable_package(adb, pkg, allow_uninstall)
        # Text is only a hint.  Always read the actual result, including when
        # Android reported a refusal: a vendor may have changed the package
        # despite a misleading response.  Keep a confirmed change undoable
        # even if the subsequent essential-function verification fails.
        try:
            after_item = probe_device(adb)
            changed = pkg in after_item.disabled
            problems = verify(state, after_item)
            diverged = reported.ok != changed or bool(problems)
            detail = ""
            if reported.ok != changed:
                detail = "command response disagrees with observed package state"
            if problems:
                detail = "; ".join(part for part in (detail, "; ".join(problems)) if part)
            # `ok` records the observed mutation for compatibility and
            # recovery; `diverged` controls the fail-closed CLI outcome.
            action = Action(pkg, "disable", changed,
                            (reported.output + ("\nstate verification failed after disable: " + detail
                                                if detail else "")).strip(), changed, diverged)
        except AdbError as exc:
            # The command has already been sent.  Preserve an explicit
            # unknown state so recovery tries to enable it rather than claiming
            # it was left intact.
            action = Action(pkg, "disable", False,
                            (reported.output + "\nstate unreadable after disable; it may have changed: " + str(exc)).strip(),
                            None, True)
        record.actions.append(action)
        write_json(record_path, record_to_dict(record))   # survive an interrupted run
        if progress:
            progress(action)
        if action.diverged:
            break
    return record


def record_to_dict(record: Record) -> Dict[str, object]:
    data = asdict(record)
    data["version"] = 2
    return data


def record_from_dict(data: Dict[str, object]) -> Record:
    if not isinstance(data, dict) or data.get("version") != 2 or not isinstance(data.get("actions"), list):
        raise PlanError("unsupported or malformed record")
    actions: List[Action] = []
    for raw in data["actions"]:  # type: ignore[index]
        if not isinstance(raw, dict):
            raise PlanError("record action is not an object")
        package = require_valid_package(raw.get("package"), "record package")
        method, ok, output = raw.get("method"), raw.get("ok"), raw.get("output")
        if method not in ("disable", "uninstall-user") or not isinstance(ok, bool) or not isinstance(output, str):
            raise PlanError("record action is invalid")
        changed = raw.get("changed", ok)
        diverged = raw.get("diverged", False)
        if changed is not None and not isinstance(changed, bool) or not isinstance(diverged, bool):
            raise PlanError("record action has invalid verification state")
        actions.append(Action(package, method, ok, output, changed, diverged))
    return Record(created=str(data.get("created", "")), device=dict(data.get("device", {})),  # type: ignore[arg-type]
                  plan_file=str(data.get("plan_file", "")),
                  allow_uninstall=bool(data.get("allow_uninstall", False)), actions=actions)


def require_record_binding(record: Record, state: DeviceState) -> None:
    serial_hash = record.device.get("serial_hash")
    if not isinstance(serial_hash, str) or not SERIAL_HASH_RE.fullmatch(serial_hash):
        raise PlanError("record has no valid device hash")
    if serial_hash != state.serial_hash:
        raise PlanError("this record belongs to a different device")


def require_backup_binding(backup: Dict[str, object], state: DeviceState) -> None:
    device = backup.get("device")
    if not isinstance(device, dict):
        raise PlanError("backup has no valid device binding")
    serial_hash = device.get("serial_hash")
    if not isinstance(serial_hash, str) or not SERIAL_HASH_RE.fullmatch(serial_hash):
        raise PlanError("backup has no valid device hash")
    if serial_hash != state.serial_hash:
        raise PlanError("this backup belongs to a different device")
    for key in ("packages", "disabled"):
        values = backup.get(key)
        if not isinstance(values, list):
            raise PlanError("backup has invalid package state")
        for package in values:
            require_valid_package(package, "backup package")


def enable_package(adb: Adb, pkg: str, method: str) -> Action:
    require_valid_package(pkg, "record package")
    if method == "uninstall-user":
        out = adb.shell(f"cmd package install-existing --user {USER} {pkg}", check=False)
        ok = "installed for user" in out or out.strip().startswith("Success")
        if ok:
            out2 = adb.shell(f"pm enable --user {USER} {pkg}", check=False)
            out = (out.strip() + "\n" + out2.strip()).strip()
        return Action(pkg, "install-existing", ok, out.strip())
    out = adb.shell(f"pm enable --user {USER} {pkg}", check=False)
    return Action(pkg, "enable", "new state: enabled" in out, out.strip())


def restore_record(adb: Adb, record: Record,
                   progress: Optional[Callable[[Action], None]] = None,
                   *, recovery_state: Optional[DeviceState] = None) -> List[Action]:
    results: List[Action] = []
    for action in reversed(record.actions):
        if action.changed is False or action.method not in ("disable", "uninstall-user"):
            continue
        if recovery_state is not None:
            live = probe_device(adb)
            require_record_binding(record, live)
            require_complete_protection(live)
            if any(live.props.get(key) != recovery_state.props.get(key)
                   for key in ("ro.build.display.id", "ro.build.version.sdk")):
                raise PlanError("firmware changed during recovery")
        result = enable_package(adb, action.package, action.method)
        # Textual enable success is also insufficient during recovery.
        try:
            restored = probe_device(adb)
            if action.package not in restored.packages or action.package in restored.disabled:
                result = Action(action.package, result.method, False,
                                (result.output + "\nstate verification failed after restore (package absent or disabled)").strip(), False, True)
        except AdbError as exc:
            result = Action(action.package, result.method, False,
                            (result.output + "\nstate unreadable after restore: " + str(exc)).strip(), None, True)
        results.append(result)
        if progress:
            progress(result)
    return results


def restore_and_verify(adb: Adb, record: Record, before: DeviceState,
                       progress: Optional[Callable[[Action], None]] = None) -> bool:
    """Restore a failed batch and prove both package and essential-role recovery."""
    try:
        results = restore_record(adb, record, progress=progress, recovery_state=before)
        after = probe_device(adb)
        require_record_binding(record, after)
        require_complete_protection(after)
        return all(result.ok for result in results) and not verify(before, after)
    except (AdbError, PlanError):
        return False


def restore_from_backup(adb: Adb, backup: Dict[str, object], state: DeviceState,
                        progress: Optional[Callable[[Action], None]] = None) -> List[Action]:
    """Re-enable whatever the backup says was enabled and is now disabled or user-removed."""
    was_installed = set(backup.get("packages", []))  # type: ignore[arg-type]
    was_disabled = set(backup.get("disabled", []))  # type: ignore[arg-type]
    was_enabled = was_installed - was_disabled
    results: List[Action] = []
    for pkg in sorted(was_installed & state.uninstalled):
        result = enable_package(adb, pkg, "uninstall-user")
        result = _verify_restored_package(adb, result)
        results.append(result)
        if progress:
            progress(result)
    for pkg in sorted(was_enabled & state.disabled):
        result = enable_package(adb, pkg, "disable")
        result = _verify_restored_package(adb, result)
        results.append(result)
        if progress:
            progress(result)
    return results


def _verify_restored_package(adb: Adb, result: Action) -> Action:
    """Do not report recovery merely because a shell command printed success."""
    try:
        state = probe_device(adb)
        if result.package not in state.packages or result.package in state.disabled:
            return Action(result.package, result.method, False,
                          (result.output + "\nstate verification failed after restore (package absent or disabled)").strip(),
                          False, True)
    except AdbError as exc:
        return Action(result.package, result.method, False,
                      (result.output + "\nstate unreadable after restore: " + str(exc)).strip(), None, True)
    return result


def drift(record: Record, state: DeviceState) -> List[Action]:
    """Actions from the record that a firmware update (or a person) has undone."""
    undone: List[Action] = []
    for action in record.actions:
        if not action.ok:
            continue
        if action.method == "disable" and action.package in state.packages \
                and action.package not in state.disabled:
            undone.append(action)
        elif action.method == "uninstall-user" and action.package in state.packages:
            undone.append(action)
    return undone


def verify(state_before: DeviceState, state_after: DeviceState) -> List[str]:
    problems: List[str] = []
    for key, reason in sorted(essential_probe_errors(state_after).items()):
        problems.append(f"could not verify {key}: {reason}")
    if state_before.home and state_after.home != state_before.home:
        problems.append(f"home screen changed from {state_before.home} to {state_after.home}")
    if state_before.ime and state_after.ime != state_before.ime:
        problems.append(f"keyboard changed from {state_before.ime} to {state_after.ime}")
    for role, holders in state_before.roles.items():
        key = f"role:{role}"
        if key in state_after.unresolved:
            if key not in essential_probe_errors(state_after):
                problems.append(f"could not verify {ROLES.get(role, role)}: {state_after.unresolved[key]}")
            continue
        after_holders = state_after.roles.get(role)
        if after_holders is None:
            problems.append(f"could not verify {ROLES.get(role, role)} holders")
            continue
        if set(after_holders) != set(holders):
            problems.append(f"{ROLES.get(role, role)} holders changed from "
                            f"{sorted(holders)} to {sorted(after_holders)}")
        for holder in holders:
            if holder in state_after.disabled or holder not in state_after.packages:
                problems.append(f"{ROLES.get(role, role)} {holder} is no longer enabled")
    for pkg in (state_before.home, state_before.ime):
        if pkg and (pkg in state_after.disabled or pkg not in state_after.packages):
            problems.append(f"{pkg} is no longer enabled")
    return problems


# --------------------------------------------------------------------------- backup


def make_backup(adb: Adb, state: DeviceState) -> Dict[str, object]:
    return {
        "version": 1,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "device": state.summary(),
        "props": state.props,
        "packages": sorted(state.packages),
        "disabled": sorted(state.disabled),
        "user_uninstalled": sorted(state.uninstalled),
        "third_party": sorted(state.third_party),
        "home": state.home,
        "keyboard": state.ime,
        "roles": state.roles,
        "settings": {
            "global": adb.shell("settings list global", check=False),
            "secure": adb.shell("settings list secure", check=False),
            "system": adb.shell("settings list system", check=False),
        },
    }


# --------------------------------------------------------------------------- files & output


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "device"


def timestamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def write_json(path: Path, data: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> Dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def device_line(summary: Dict[str, object]) -> str:
    return (f"{summary.get('manufacturer')} {summary.get('model')} "
            f"(Android {summary.get('android')}, build {summary.get('build')})")


def print_plan(plan: Plan) -> None:
    print(f"Device: {device_line(plan.device)}")
    print(f"Profiles: {', '.join(plan.profiles) or 'none'}   OEM: {plan.oem}")
    print(f"Protected (never touched): {len(plan.protected)} packages, including "
          f"home={plan.device.get('home')} keyboard={plan.device.get('keyboard')}")
    print()
    if plan.items:
        print(f"WILL DISABLE ({len(plan.items)}):")
        width = max(len(i.package) for i in plan.items)
        for item in plan.items:
            note = item.note or item.uad_description
            level = f" [{item.uad_removal}]" if item.uad_removal else ""
            print(f"  {item.category:<10} {item.package:<{width}}  {note}{level}")
    else:
        print("WILL DISABLE: nothing (no listed package is installed and enabled)")
    if plan.questions:
        print()
        print(f"ASK THE OWNER ({len(plan.questions)}) - disabled only when named with --remove:")
        width = max(len(q["package"]) for q in plan.questions)
        for idx, q in enumerate(plan.questions, 1):
            print(f"  [{idx:>2}] {q['package']:<{width}}  {q['note']}")
    counts = {k: len(v) for k, v in plan.skipped.items() if v}
    if counts:
        print()
        print("Skipped: " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in counts.items()))
    if plan.warnings:
        print()
        print("Warnings:")
        for warning in plan.warnings:
            print(f"  - {warning}")


def print_action(action: Action) -> None:
    mark = "ok " if action.ok else "FAIL"
    print(f"  {mark} {action.method:<16} {action.package}   {action.output.splitlines()[0] if action.output else ''}")


# --------------------------------------------------------------------------- commands


def make_adb(args: argparse.Namespace) -> Adb:
    return Adb(serial=args.serial, adb_path=args.adb)


def cmd_probe(args: argparse.Namespace) -> int:
    adb = make_adb(args)
    state = probe_device(adb)
    protected = protected_packages(state, load_never())
    summary = state.summary()
    summary["protected"] = len(protected)
    summary["profiles"] = [p.name for p in profile_files(state.oem)]
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    print(f"Device:      {device_line(summary)}")
    print(f"OEM profile: {state.oem}  ({', '.join(summary['profiles'])})")  # type: ignore[arg-type]
    print(f"Packages:    {len(state.packages)} installed, {len(state.disabled)} disabled, "
          f"{len(state.uninstalled)} user-removed, {len(state.third_party)} third-party")
    print(f"Home:        {state.home}")
    print(f"Keyboard:    {state.ime}")
    for role, holders in state.roles.items():
        if role == "android.app.role.HOME" and holders == [state.home]:
            continue
        print(f"{ROLES.get(role, role).capitalize() + ':':<13}{', '.join(holders)}")
    if state.unresolved:
        print("Unresolved reads (not treated as packages):")
        for key, reason in sorted(state.unresolved.items()):
            print(f"  {key}: {reason}")
    print(f"Protected:   {len(protected)} packages will never be touched")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    adb = make_adb(args)
    state = probe_device(adb)
    backup = make_backup(adb, state)
    path = BACKUP_DIR / f"backup-{slug(str(state.summary()['model']))}-{timestamp()}.json"
    write_json(path, backup)
    print(f"Backup written: {path}")
    print(f"  {len(state.packages)} packages ({len(state.disabled)} disabled), settings snapshot, "
          f"home={state.home}")
    return 0


def split_csv(values: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    for value in values or []:
        out.extend(v.strip() for v in value.split(",") if v.strip())
    return out


def cmd_plan(args: argparse.Namespace) -> int:
    adb = make_adb(args)
    state = probe_device(adb)
    oem = args.profile or state.oem
    files = profile_files(oem)
    entries = load_entries(files)
    uad = None if args.no_uad else uadlist.load(offline=args.offline)
    plan = build_plan(state, entries, load_never(), keep=split_csv(args.keep),
                      remove=split_csv(args.remove), broad=args.broad, uad=uad,
                      profiles=[f.name for f in files])
    path = Path(args.out) if args.out else BACKUP_DIR / f"plan-{slug(str(state.summary()['model']))}-{timestamp()}.json"
    write_json(path, plan_to_dict(plan))
    if args.json:
        print(json.dumps(plan_to_dict(plan), indent=2, sort_keys=True))
    else:
        print_plan(plan)
        print()
        print(f"Plan written: {path}")
        print("Nothing has been changed. Review, answer the questions with --remove, then: "
              f"apply --plan {path} --yes")
    return 0


def confirm(prompt: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cmd_apply(args: argparse.Namespace) -> int:
    plan = plan_from_dict(read_json(Path(args.plan)))
    adb = make_adb(args)
    state = probe_device(adb)
    require_complete_protection(state)
    require_plan_binding(plan, state)
    if args.allow_uninstall:
        raise PlanError("--allow-uninstall is disabled by the conservative policy")
    if args.dry_run:
        for item in plan.items:
            print(f"adb shell pm disable-user --user {USER} {item.package}")
        return 0
    if not plan.items:
        print("The plan has nothing to disable.")
        return 0
    print_plan(plan)
    print()
    if not args.yes and not confirm(f"Disable these {len(plan.items)} packages now?"):
        print("Not applied. Re-run with --yes once the owner has agreed.")
        return 2
    # The owner may take time to confirm.  Nothing read before that consent is
    # authoritative for a mutation.
    state = probe_device(adb)
    require_complete_protection(state)
    require_plan_binding(plan, state)
    require_plan_selection(plan, state)
    backup = make_backup(adb, state)
    model = slug(str(state.summary()["model"]))
    backup_path = BACKUP_DIR / f"backup-{model}-{timestamp()}.json"
    write_json(backup_path, backup)
    record_path = BACKUP_DIR / f"record-{model}-{timestamp()}.json"
    print(f"Backup written: {backup_path}")
    print(f"Applying; record: {record_path}")
    record = apply_plan(adb, plan, state, args.plan, False, record_path,
                        progress=print_action)
    try:
        after = probe_device(adb)
        require_record_binding(record, after)
        require_complete_protection(after)
        problems = verify(state, after)
    except (AdbError, PlanError) as exc:
        print(f"Final verification failed: {exc}")
        after = None
        problems = []
    done = sum(1 for a in record.actions if a.ok and a.method in ("disable", "uninstall-user"))
    failed = [a for a in record.actions if not a.ok]
    print()
    print(f"Done: {done} disabled, {len(failed)} failed.")
    if failed:
        print("Failed or uncertain (no success is claimed without a live read):")
        for action in failed:
            print(f"  {action.package}: {action.output.splitlines()[0] if action.output else ''}")
    if after is None or problems or any(a.diverged for a in record.actions):
        for problem in problems:
            print(f"  - {problem}")
        if restore_and_verify(adb, record, state, progress=print_action):
            print("Recovery confirmed.")
        else:
            print(f"Recovery pending. Inspect the device and record: {record_path}")
        return 1
    print("Verified: home, keyboard, phone and messaging holders unchanged.")
    optional_unresolved = {key: reason for key, reason in after.unresolved.items()
                           if key not in essential_probe_errors(after)}
    if optional_unresolved:
        print("Not verified (optional role reads unavailable):")
        for key, reason in sorted(optional_unresolved.items()):
            print(f"  {key}: {reason}")
    print(f"Undo any time: tools/debloat.py restore --record {record_path}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    adb = make_adb(args)
    if args.record:
        record = record_from_dict(read_json(Path(args.record)))
        state = probe_device(adb)
        require_record_binding(record, state)
        results = restore_record(adb, record, progress=print_action)
    else:
        backup = read_json(Path(args.backup))
        state = probe_device(adb)
        require_backup_binding(backup, state)
        results = restore_from_backup(adb, backup, state, progress=print_action)
    ok = sum(1 for r in results if r.ok)
    print(f"Restored {ok}/{len(results)} packages.")
    return 0 if ok == len(results) else 1


def cmd_check(args: argparse.Namespace) -> int:
    adb = make_adb(args)
    record = record_from_dict(read_json(Path(args.record)))
    state = probe_device(adb)
    require_complete_protection(state)
    require_record_binding(record, state)
    undone = drift(record, state)
    if not undone:
        print("No drift: everything in the record is still disabled.")
        return 0
    print(f"Drift: {len(undone)} packages are enabled again (a firmware update, most likely):")
    for action in undone:
        print(f"  {action.package}")
    if not args.fix:
        print("Re-run with --fix to disable them again.")
        return 1
    oem = state.oem
    profiles = [path.name for path in profile_files(oem)]
    require_profile(state, oem, profiles)
    if record.device.get("oem_profile") != oem:
        raise PlanError("record OEM profile mismatch")
    if not args.yes and not confirm(f"Disable these {len(undone)} drifted packages now?"):
        print("Not fixed. Re-run with --fix --yes once the owner has agreed.")
        return 2
    # Re-read after approval, then require every drifted item to be a locally
    # eligible profile selection.  Records are not authority to disable a new
    # package after a firmware update.
    state = probe_device(adb)
    require_complete_protection(state)
    require_record_binding(record, state)
    require_profile(state, oem, profiles)
    allowed = {item.package for item in build_plan(
        state, load_entries(profile_files(state.oem)), load_never(),
        uad=uadlist.load(offline=True),
        profiles=[path.name for path in profile_files(state.oem)]).items}
    if any(action.package not in allowed for action in undone):
        raise PlanError("record drift is not eligible under the current conservative policy")
    dependency_metadata = uadlist.load(offline=True)
    dependency_order = dependency_safe_order(state, [action.package for action in undone], dependency_metadata)
    undone_by_package = {action.package: action for action in undone}
    undone = [undone_by_package[package] for package in dependency_order]
    live_protected = protected_packages(state, load_never())
    fixed = 0
    for action in undone:
        # Re-read every time: an item can become protected (or essential role
        # probing can become incomplete) between two otherwise safe fixes.
        live_state = probe_device(adb)
        require_complete_protection(live_state)
        require_record_binding(record, live_state)
        require_profile(live_state, oem, profiles)
        live_allowed = {item.package for item in build_plan(
            live_state, load_entries(profile_files(live_state.oem)), load_never(),
            uad=uadlist.load(offline=True),
            profiles=[path.name for path in profile_files(live_state.oem)]).items}
        if action.package not in live_allowed:
            print(f"  skip {action.package}: no longer eligible under the live conservative policy")
            break
        live_protected = protected_packages(live_state, load_never())
        if action.package in live_protected:
            print(f"  skip {action.package}: {live_protected[action.package]}")
            break
        require_valid_package(action.package, "record package")
        _require_effective_dependencies(live_state, {action.package}, dependency_metadata)
        result = disable_package(adb, action.package)
        # Do not trust a success-looking shell response.  Check both the item
        # and the essential roles before considering the next drifted package.
        after_item = probe_device(adb)
        if action.package not in after_item.disabled or verify(state, after_item):
            result = Action(action.package, "disable", False,
                            (result.output + "\nstate verification failed after check --fix").strip())
        print_action(result)
        fixed += int(result.ok)
        if not result.ok:
            break
    print(f"Fixed {fixed}/{len(undone)}.")
    return 0 if fixed == len(undone) else 1


def cmd_lookup(args: argparse.Namespace) -> int:
    entries = load_all_entries()
    uad = None if args.no_uad else uadlist.load(offline=args.offline)
    state = probe_device(make_adb(args)) if args.device else None
    for term in args.terms:
        needle = term.lower()
        print(f"== {term}")
        hits = [e for e in entries if needle in e.package.lower() or needle in e.note.lower()]
        for entry in hits:
            print(f"  profile {entry.source:<12} {entry.category:<10} {entry.package}  {entry.note}")
        meta = uadlist.info(uad, term)
        shown = set()
        if meta:
            shown.add(term)
            print(f"  community {meta['list']}/{meta['removal']}: {term}")
            for line in meta["description"].splitlines()[:6]:
                print(f"      {line}")
        for pkg, info in uadlist.search(uad, term, limit=args.limit):
            if pkg in shown:
                continue
            print(f"  community {info.get('list', '')}/{info.get('removal', '')}: {pkg}  "
                  f"{uadlist.first_line(info.get('description', ''))}")
        if state:
            for pkg in sorted(p for p in state.packages if needle in p.lower()):
                status = "disabled" if pkg in state.disabled else "enabled"
                print(f"  on device: {pkg} ({status})")
        if not hits and not meta and not uad:
            print("  (not in the bundled profiles; community list unavailable offline)")
    return 0


def parse_mdns_services(out: str) -> Dict[str, List[str]]:
    """`adb mdns services` -> {"pairing": [ip:port, ...], "connect": [ip:port, ...]}."""
    found: Dict[str, List[str]] = {"pairing": [], "connect": []}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 3 or ":" not in parts[-1]:
            continue
        service, addr = parts[1], parts[-1]
        if "_adb-tls-pairing" in service:
            found["pairing"].append(addr)
        elif "_adb-tls-connect" in service or "_adb._tcp" in service:
            found["connect"].append(addr)
    return found


def cmd_connect(args: argparse.Namespace) -> int:
    adb = make_adb(args)
    pair_target = args.pair
    host = args.host
    if args.discover or not host:
        services = parse_mdns_services(adb.run("mdns", "services", check=False))
        if not services["connect"] and not services["pairing"]:
            raise AdbError("no device advertises Wi-Fi debugging on this network. On the phone: "
                           "Developer options > Wireless debugging > on, then 'Pair device with "
                           "pairing code' and pass --code.")
        if args.code and not pair_target and services["pairing"]:
            pair_target = services["pairing"][0]
        if not host and services["connect"]:
            host = services["connect"][0]
        print(f"Discovered: pairing={services['pairing'] or '-'} connect={services['connect'] or '-'}")
    if pair_target:
        if not args.code:
            raise AdbError("--pair needs --code (the six-digit code shown on the phone)")
        print(adb.run("pair", pair_target, args.code, check=False).strip())
    if not host:
        raise AdbError("nothing to connect to: pass a host or run --discover with Wireless debugging on")
    target = host if ":" in host else f"{host}:5555"
    print(adb.run("connect", target, check=False).strip())
    print(f"Use --serial {target} for the other commands.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="debloat.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--serial", "-s", help="adb serial when more than one device is connected")
    parser.add_argument("--adb", help="path to the adb binary")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("probe", help="describe the connected device").set_defaults(func=cmd_probe)
    sub.add_parser("backup", help="snapshot package state and settings").set_defaults(func=cmd_backup)

    p = sub.add_parser("plan", help="compute what would be disabled; changes nothing")
    p.add_argument("--profile", help="force an OEM profile (samsung, xiaomi, oppo, vivo, motorola, "
                                     "google, amazon); default: detect")
    p.add_argument("--keep", action="append", help="packages to leave alone (comma-separated, repeatable)")
    p.add_argument("--remove", action="append", help="'ask' packages the owner wants gone "
                                                      "(comma-separated, repeatable)")
    p.add_argument("--broad", nargs="?", const="oem", choices=["oem", "all"],
                   help="also include everything the community list marks Recommended for OEM/"
                        "carrier/misc packages ('all' adds Google and AOSP ones). Aggressive; "
                        "review every line.")
    p.add_argument("--no-uad", action="store_true", help="do not consult the community list")
    p.add_argument("--offline", action="store_true", help="never download the community list")
    p.add_argument("--out", help="plan file path (default: backups/plan-<model>-<time>.json)")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", help="disable the packages in a plan file")
    p.add_argument("--plan", required=True)
    p.add_argument("--yes", action="store_true", help="the owner has agreed to the plan")
    p.add_argument("--allow-uninstall", action="store_true",
                   help="if `pm disable-user` is refused, fall back to `pm uninstall -k --user 0` "
                        "(reversible with restore)")
    p.add_argument("--dry-run", action="store_true", help="print the adb commands and exit")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("restore", help="undo a record, or re-enable everything from a backup")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--record")
    g.add_argument("--backup")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("check", help="what a firmware update re-enabled")
    p.add_argument("--record", required=True)
    p.add_argument("--fix", action="store_true")
    p.add_argument("--yes", action="store_true", help="the owner has agreed to fix the listed drift")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("lookup", help="what a package is")
    p.add_argument("terms", nargs="+", help="package names or words (e.g. 'glance', 'bixby')")
    p.add_argument("--device", action="store_true", help="also show matches installed on the device")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--no-uad", action="store_true")
    p.add_argument("--offline", action="store_true")
    p.set_defaults(func=cmd_lookup)

    p = sub.add_parser("connect", help="adb connect (and pair) over Wi-Fi")
    p.add_argument("host", nargs="?", help="ip or ip:port of the device (omit with --discover)")
    p.add_argument("--discover", action="store_true",
                   help="find the pairing/connect ports with `adb mdns services` (same Wi-Fi)")
    p.add_argument("--pair", help="ip:port shown under 'Pair device with pairing code'")
    p.add_argument("--code", help="the six-digit pairing code")
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser("parent", help="parent mode: make a parent's phone harder to scam "
                                      "(audit, apply, restore, card, finish)")
    import parent  # late: parent.py imports this module
    parent.add_commands(p)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (AdbError, PlanError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.modules.setdefault("debloat", sys.modules[__name__])   # parent.py's `import debloat` is this module
    sys.exit(main())
