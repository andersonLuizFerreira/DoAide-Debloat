"""Behaviour tests for tools/debloat.py against a scripted fake device.

Run:  python3 -m unittest discover -s tests -v     (stdlib only; pytest also works)
"""
from __future__ import annotations

import json
import argparse
import os
import re
import shlex
import sys
import tempfile
import unittest
import dataclasses
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import debloat  # noqa: E402

SAMSUNG_PROPS = {
    "ro.product.manufacturer": "samsung",
    "ro.product.brand": "samsung",
    "ro.product.model": "SM-A546E",
    "ro.product.device": "a54x",
    "ro.product.name": "a54xnsxx",
    "ro.build.version.release": "14",
    "ro.build.version.sdk": "34",
    "ro.build.display.id": "UP1A.231005.007.A546EXXS9CXK1",
}

ANDROID10_PROPS = {
    **SAMSUNG_PROPS,
    "ro.product.model": "SM-J400M",
    "ro.product.device": "j4lte",
    "ro.product.name": "j4lteub",
    "ro.build.version.release": "10",
    "ro.build.version.sdk": "29",
    "ro.build.display.id": "QP1A.190711.020.J400MUBUCCUI1",
}

HOME = "com.sec.android.app.launcher"
IME = "com.samsung.android.honeyboard"
DIALER = "com.samsung.android.dialer"
SMS = "com.samsung.android.messaging"

BASE_PACKAGES = [
    "android", "com.android.systemui", "com.android.settings", "com.android.providers.contacts",
    "com.google.android.gms", "com.android.vending",
    HOME, IME, DIALER, SMS,
    "com.samsung.android.rubin.app",      # telemetry -> plan
    "com.samsung.android.app.spage",      # ads -> plan (fake device refuses disable-user)
    "com.samsung.android.app.tips",       # junk -> plan
    "com.samsung.android.spay",           # ask
    "com.samsung.android.bixby.agent",    # ask
    "com.glance.internet",                # ads (generic) -> plan
    "com.facebook.system",                # junk, already disabled on the fake
    "com.samsung.android.kgclient",       # never-disable
    "com.example.thirdparty",             # user-installed, unknown
    "com.oem.unknownthing",               # unknown system package
]


class FakeDevice:
    """Just enough of `adb` to drive the tool. Mutations are recorded in `log`."""

    def __init__(self, props=None, packages=None, disabled=(), refuse_disable=(), serial="FAKE123",
                 roles=True, refuse_style="samsung", role_responses=None, settings=None,
                 home_response=None, pretend_disable=()):
        self.props = dict(props or SAMSUNG_PROPS)
        self.packages = {p: {"installed": True, "enabled": True} for p in (packages or BASE_PACKAGES)}
        for p in disabled:
            self.packages[p]["enabled"] = False
        self.refuse_disable = set(refuse_disable)
        self.refuse_style = refuse_style
        self.pretend_disable = set(pretend_disable)
        self.serial = serial
        self.roles_supported = roles
        self.role_responses = role_responses or {}
        self.settings = settings or {}
        self.home_response = home_response
        self.log = []

    # -- state helpers
    def installed(self):
        return [p for p, s in self.packages.items() if s["installed"]]

    def __call__(self, args):
        args = list(args)
        if args[:2] == ["-s", self.serial]:
            args = args[2:]
        if args[:2] == ["devices", "-l"]:
            return 0, f"List of devices attached\n{self.serial}   device usb:1-1 product:x model:SM_A546E device:a54x transport_id:1\n"
        if args[0] == "shell":
            return self.shell(args[1])
        return 1, f"unsupported: {args}"

    def shell(self, cmd):
        self.log.append(cmd)
        parts = shlex.split(cmd)
        if parts == ["getprop"]:
            return 0, "".join(f"[{k}]: [{v}]\n" for k, v in self.props.items())
        if parts[0] == "getprop":
            return 0, self.props.get(parts[1], "") + "\n"
        if parts[:3] == ["pm", "list", "packages"]:
            flag = parts[3] if len(parts) > 3 else ""
            if flag == "-d":
                pkgs = [p for p, s in self.packages.items() if s["installed"] and not s["enabled"]]
            elif flag == "-u":
                pkgs = list(self.packages)
            elif flag == "-3":
                pkgs = [p for p in self.installed() if p.startswith("com.example.")]
            else:
                pkgs = self.installed()
            return 0, "".join(f"package:{p}\r\n" for p in pkgs)   # CRLF on purpose
        if parts[:3] == ["cmd", "package", "resolve-activity"]:
            if self.home_response is not None:
                return self.home_response
            return 0, ("priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true\n"
                       f"{HOME}/.activities.LauncherActivity\n")
        if parts[:3] == ["settings", "get", "secure"]:
            key = parts[3]
            values = {"default_input_method": f"{IME}/.service.HoneyBoardService",
                      "sms_default_application": SMS}
            if key in self.settings:
                return self.settings[key]
            return 0, values.get(key, "null") + "\n"
        if parts[:2] == ["settings", "list"]:
            return 0, "some_setting=1\n"
        if parts[:3] == ["cmd", "role", "get-role-holders"]:
            if parts[3] in self.role_responses:
                return self.role_responses[parts[3]]
            if self.roles_supported == "unknown_command":
                return 255, "Unknown command: get-role-holders\n"
            if not self.roles_supported:
                return 1, "Error: unknown command 'role'\n"
            holders = {"android.app.role.HOME": HOME, "android.app.role.DIALER": DIALER,
                       "android.app.role.SMS": SMS}
            return 0, holders.get(parts[3], "") + "\n"
        if parts[:2] == ["pm", "disable-user"]:
            pkg = parts[-1]
            if pkg not in self.packages or not self.packages[pkg]["installed"]:
                return 0, f"Error: java.lang.IllegalArgumentException: Unknown package: {pkg}\n"
            if pkg in self.refuse_disable:
                if self.refuse_style == "coloros":   # seen on OxygenOS 16: exit 0, state unchanged
                    return 0, f"Package {pkg} new state: default\n"
                return 0, f"Error: java.lang.SecurityException: Cannot disable a protected package: {pkg}\n"
            if pkg in self.pretend_disable:
                return 0, f"Package {pkg} new state: disabled-user\n"
            self.packages[pkg]["enabled"] = False
            return 0, f"Package {pkg} new state: disabled-user\n"
        if parts[:2] == ["pm", "enable"]:
            pkg = parts[-1]
            if pkg in self.packages and self.packages[pkg]["installed"]:
                self.packages[pkg]["enabled"] = True
                return 0, f"Package {pkg} new state: enabled\n"
            return 0, f"Error: Unknown package: {pkg}\n"
        if parts[:2] == ["pm", "uninstall"]:
            pkg = parts[-1]
            if pkg in self.packages:
                self.packages[pkg]["installed"] = False
                return 0, "Success\n"
            return 0, "Failure [not installed for 0]\n"
        if parts[:3] == ["cmd", "package", "install-existing"]:
            pkg = parts[-1]
            if pkg in self.packages:
                self.packages[pkg]["installed"] = True
                self.packages[pkg]["enabled"] = True
                return 0, f"Package {pkg} installed for user: 0\n"
            return 0, f"Error: Package {pkg} doesn't exist\n"
        return 1, f"/system/bin/sh: {parts[0]}: not found\n"


def make(fake: FakeDevice) -> debloat.Adb:
    return debloat.Adb(runner=fake)


class ProbeTests(unittest.TestCase):
    def test_probe_reads_state_and_protects_live_roles(self):
        fake = FakeDevice(disabled=["com.facebook.system"])
        state = debloat.probe_device(make(fake))
        self.assertEqual(state.oem, "samsung")
        self.assertEqual(state.home, HOME)
        self.assertEqual(state.ime, IME)
        self.assertEqual(state.roles["android.app.role.DIALER"], [DIALER])
        self.assertIn("com.facebook.system", state.disabled)
        self.assertEqual(state.third_party, {"com.example.thirdparty"})
        self.assertNotIn("FAKE123", json.dumps(state.summary()))   # no serial in anything we write
        protected = debloat.protected_packages(state, debloat.load_never())
        for pkg in (HOME, IME, DIALER, SMS, "com.samsung.android.kgclient", "android",
                    "com.android.providers.contacts", "com.google.android.gms"):
            self.assertIn(pkg, protected, pkg)

    def test_roles_fall_back_to_settings_on_old_android(self):
        fake = FakeDevice(roles=False)
        state = debloat.probe_device(make(fake))
        self.assertEqual(state.roles.get("android.app.role.SMS"), [SMS])
        self.assertNotIn("android.app.role.DIALER", state.roles)
        self.assertIn("role:android.app.role.DIALER", state.unresolved)
        self.assertEqual(state.home, HOME)

    def test_android10_unknown_subcommand_uses_valid_fallback_without_false_rollback(self):
        fake = FakeDevice(props=ANDROID10_PROPS, roles="unknown_command",
                          settings={"dialer_default_application": (0, DIALER + "\n")})
        before = debloat.probe_device(make(fake))
        after = debloat.probe_device(make(fake))
        self.assertEqual(before.roles["android.app.role.SMS"], [SMS])
        self.assertEqual(before.roles["android.app.role.DIALER"], [DIALER])
        self.assertNotIn("Unknown", json.dumps(before.roles))
        self.assertEqual(debloat.essential_probe_errors(before), {})
        self.assertEqual(debloat.verify(before, after), [])

    def test_unknown_role_uses_fallback_but_empty_role_remains_authoritative(self):
        fake = FakeDevice(role_responses={
            "android.app.role.SMS": (0, "Unknown\n"),
            "android.app.role.DIALER": (0, "\n"),
        }, settings={
            "sms_default_application": (1, "error: unavailable\n"),
            "dialer_default_application": (0, "nullXYZ\n"),
        })
        state = debloat.probe_device(make(fake))
        self.assertNotIn("android.app.role.SMS", state.roles)
        self.assertEqual(state.roles["android.app.role.DIALER"], [])
        self.assertIn("role:android.app.role.SMS", state.unresolved)
        self.assertNotIn("role:android.app.role.DIALER", state.unresolved)

    def test_role_errors_are_case_insensitive_and_empty_success_is_not_an_error(self):
        fake = FakeDevice(
            role_responses={
                "android.app.role.HOME": (0, "uNkNoWn\n"),
                "android.app.role.BROWSER": (1, "EXCEPTION: UNKNOWN COMMAND\n"),
                "android.app.role.EMERGENCY": (0, "\n"),
            })
        state = debloat.probe_device(make(fake))
        self.assertNotIn("android.app.role.HOME", state.roles)
        self.assertIn("role:android.app.role.HOME", state.unresolved)
        self.assertEqual(state.roles["android.app.role.EMERGENCY"], [])
        self.assertIn("role:android.app.role.BROWSER", state.unresolved)

    def test_only_exact_installed_packages_are_accepted_from_roles_and_fallbacks(self):
        fake = FakeDevice(
            role_responses={
                "android.app.role.HOME": (0, f"{HOME}\nnot/a/package\n"),
                "android.app.role.SMS": (0, "com.not.installed\n"),
                "android.app.role.DIALER": (255, "Unknown command: get-role-holders\n"),
            },
            settings={
                "sms_default_application": (0, "not a package\n"),
                "dialer_default_application": (0, "com.not.installed/.Dialer\n"),
            })
        state = debloat.probe_device(make(fake))
        self.assertEqual(state.roles["android.app.role.HOME"], [HOME])
        self.assertNotIn("android.app.role.SMS", state.roles)
        self.assertNotIn("android.app.role.DIALER", state.roles)
        errors = debloat.essential_probe_errors(state)
        self.assertIn("role:android.app.role.SMS", errors)
        self.assertIn("role:android.app.role.DIALER", errors)
        with self.assertRaises(debloat.PlanError):
            debloat.require_complete_protection(state)

    def test_home_and_ime_must_resolve_to_installed_packages(self):
        fake = FakeDevice(
            home_response=(0, "com.not.installed/.Home\n"),
            settings={"default_input_method": (0, "Unknown\n")})
        state = debloat.probe_device(make(fake))
        self.assertIsNone(state.home)
        self.assertIsNone(state.ime)
        self.assertEqual(set(debloat.essential_probe_errors(state)), {"home", "ime"})

    def test_home_metadata_does_not_mistake_component_package_words_for_diagnostics(self):
        for package in ("com.example.errorfree", "com.example.exceptional"):
            with self.subTest(package=package):
                fake = FakeDevice(
                    packages=BASE_PACKAGES + [package],
                    home_response=(0, "priority=0 preferredOrder=0\n"
                                      + package + "/.LauncherActivity\n"),
                )
                state = debloat.probe_device(make(fake))
                self.assertEqual(state.home, package)
                self.assertNotIn("home", state.unresolved)

    def test_home_accepts_priority_package_prefix_with_or_without_metadata(self):
        package = "priority.example.launcher"
        for metadata in ("", "priority=0 preferredOrder=0\n"):
            with self.subTest(metadata=bool(metadata)):
                fake = FakeDevice(
                    packages=BASE_PACKAGES + [package],
                    home_response=(0, metadata + package + "/.LauncherActivity\n"),
                )
                state = debloat.probe_device(make(fake))
                self.assertEqual(state.home, package)
                self.assertNotIn("home", state.unresolved)

    def test_home_conflicting_installed_components_are_inconclusive(self):
        second_home = "com.glance.internet"
        for components in ((HOME, second_home), (second_home, HOME)):
            with self.subTest(components=components):
                fake = FakeDevice(home_response=(
                    0, "\n".join(f"{package}/.Launcher" for package in components) + "\n"))
                state = debloat.probe_device(make(fake))
                self.assertIsNone(state.home)
                self.assertIn("home", state.unresolved)
                with self.assertRaises(debloat.PlanError):
                    debloat.require_complete_protection(state)

    def test_home_rejects_diagnostic_even_when_a_component_is_present(self):
        fake = FakeDevice(
            packages=BASE_PACKAGES + ["com.example.errorfree"],
            home_response=(0, "priority=0 preferredOrder=0\n"
                            "com.example.errorfree/.LauncherActivity\n"
                            "Error: service unavailable\n"),
        )
        state = debloat.probe_device(make(fake))
        self.assertIsNone(state.home)
        self.assertIn("home", state.unresolved)

    def test_home_ime_and_fallback_reject_malformed_installed_components(self):
        for source, malformed in (
                ("home", f"{HOME}/"),
                ("home", f"{HOME}/.activities/extra"),
                ("ime", f"{IME}/"),
                ("ime", f"{IME}/.service/extra"),
                ("dialer fallback", f"{DIALER}/"),
                ("dialer fallback", f"{DIALER}/.Dialer/extra")):
            with self.subTest(source=source, malformed=malformed):
                kwargs = {}
                if source == "home":
                    kwargs["home_response"] = (0, malformed + "\n")
                elif source == "ime":
                    kwargs["settings"] = {"default_input_method": (0, malformed + "\n")}
                else:
                    kwargs["roles"] = "unknown_command"
                    kwargs["settings"] = {"dialer_default_application": (0, malformed + "\n")}
                state = debloat.probe_device(make(FakeDevice(**kwargs)))
                expected = "home" if source == "home" else "ime" if source == "ime" else "role:android.app.role.DIALER"
                self.assertIn(expected, state.unresolved)

    def test_multiple_holders_are_preserved_and_real_holder_change_fails_verification(self):
        second = "com.example.thirdparty"
        fake = FakeDevice(role_responses={
            "android.app.role.SMS": (0, f"{SMS};{second}\n"),
        })
        before = debloat.probe_device(make(fake))
        self.assertEqual(before.roles["android.app.role.SMS"], [SMS, second])
        fake.role_responses["android.app.role.SMS"] = (0, f"{second}\n")
        after = debloat.probe_device(make(fake))
        problems = debloat.verify(before, after)
        self.assertTrue(any("holders changed" in problem for problem in problems), problems)

    def test_role_holders_with_diagnostic_words_are_not_replaced_by_fallback(self):
        errorfree = "com.example.errorfree"
        exceptional = "com.example.exceptional"
        fake = FakeDevice(
            packages=BASE_PACKAGES + [errorfree, exceptional],
            role_responses={
                "android.app.role.SMS": (0, f"{errorfree};{exceptional}\n"),
            },
            settings={"sms_default_application": (0, SMS + "\n")},
        )
        state = debloat.probe_device(make(fake))
        self.assertEqual(state.roles["android.app.role.SMS"], [errorfree, exceptional])
        self.assertNotIn("role:android.app.role.SMS", state.unresolved)
        with self.assertRaises(debloat.PlanError):
            debloat.build_plan(state, [], debloat.load_never(),
                               remove=[errorfree, exceptional])

    def test_nonzero_role_diagnostic_uses_valid_fallback(self):
        fake = FakeDevice(
            role_responses={"android.app.role.SMS": (255, "ExCePtIoN: role unavailable\n")},
            settings={"sms_default_application": (0, SMS + "\n")},
        )
        state = debloat.probe_device(make(fake))
        self.assertEqual(state.roles["android.app.role.SMS"], [SMS])
        self.assertNotIn("role:android.app.role.SMS", state.unresolved)

    def test_incomplete_after_read_cannot_be_reported_as_verified(self):
        fake = FakeDevice()
        before = debloat.probe_device(make(fake))
        fake.role_responses["android.app.role.SMS"] = (1, "error: service unavailable\n")
        fake.settings["sms_default_application"] = (1, "error: unavailable\n")
        after = debloat.probe_device(make(fake))
        problems = debloat.verify(before, after)
        self.assertTrue(any("could not verify" in problem for problem in problems), problems)

    def test_crlf_package_lists_are_parsed(self):
        self.assertEqual(debloat.parse_package_list("package:a.b\r\npackage:c.d\r\n"), {"a.b", "c.d"})

    def test_oem_detection(self):
        self.assertEqual(debloat.detect_oem({"ro.product.manufacturer": "Xiaomi"}), "xiaomi")
        self.assertEqual(debloat.detect_oem({"ro.product.manufacturer": "OnePlus"}), "oppo")
        self.assertEqual(debloat.detect_oem({"ro.product.manufacturer": "realme"}), "oppo")
        self.assertEqual(debloat.detect_oem({"ro.product.manufacturer": "iQOO", "ro.product.brand": "vivo"}), "vivo")
        self.assertEqual(debloat.detect_oem({"ro.product.manufacturer": "Fairphone"}), "other")

    def test_no_device_gives_instructions(self):
        def runner(args):
            return 0, "List of devices attached\n\n"
        with self.assertRaises(debloat.AdbError) as ctx:
            debloat.probe_device(debloat.Adb(runner=runner))
        self.assertIn("USB debugging", str(ctx.exception))

    def test_unauthorized_device_is_explained(self):
        def runner(args):
            return 0, "List of devices attached\nABC\tunauthorized\n"
        with self.assertRaises(debloat.AdbError) as ctx:
            debloat.probe_device(debloat.Adb(runner=runner))
        self.assertIn("Allow USB debugging", str(ctx.exception))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDevice(disabled=["com.facebook.system"])
        self.state = debloat.probe_device(make(self.fake))
        self.never = debloat.load_never()
        self.entries = debloat.load_entries(debloat.profile_files("samsung"))

    def plan(self, **kw):
        return debloat.build_plan(self.state, self.entries, self.never, profiles=["generic.txt", "samsung.txt"], **kw)

    def test_default_plan_has_only_installed_active_categories(self):
        plan = self.plan()
        pkgs = set(plan.packages())
        self.assertEqual(pkgs, {"com.samsung.android.rubin.app", "com.samsung.android.app.spage",
                                "com.samsung.android.app.tips", "com.glance.internet"})
        self.assertIn("com.facebook.system", plan.skipped["already_disabled"])
        self.assertIn("com.samsung.android.kgclient", plan.protected)
        self.assertNotIn("com.samsung.android.kgclient", pkgs)
        self.assertTrue(plan.skipped["not_installed"])          # most of the profile is not on this phone
        self.assertNotIn("com.oem.unknownthing", pkgs)            # never invents packages

    def test_ask_items_become_questions_until_named(self):
        plan = self.plan()
        asked = {q["package"] for q in plan.questions}
        self.assertEqual(asked, {"com.samsung.android.spay", "com.samsung.android.bixby.agent"})
        plan2 = self.plan(remove=["com.samsung.android.spay"])
        self.assertIn("com.samsung.android.spay", plan2.packages())
        self.assertEqual({q["package"] for q in plan2.questions}, {"com.samsung.android.bixby.agent"})

    def test_keep_wins_and_remove_refuses_protected(self):
        plan = self.plan(keep=["com.glance.internet"])
        self.assertNotIn("com.glance.internet", plan.packages())
        self.assertIn("com.glance.internet", plan.skipped["kept"])
        with self.assertRaises(debloat.PlanError):
            self.plan(remove=[HOME])
        with self.assertRaises(debloat.PlanError):
            self.plan(remove=["com.samsung.android.kgclient"])

    def test_remove_of_unlisted_installed_package_is_refused(self):
        with self.assertRaisesRegex(debloat.PlanError, "not classified"):
            self.plan(remove=["com.example.thirdparty"])
        plan2 = self.plan(remove=["com.not.installed"])
        self.assertNotIn("com.not.installed", plan2.packages())
        self.assertTrue(any("not installed" in w for w in plan2.warnings))

    def test_keep_wins_when_same_package_is_named_for_removal(self):
        plan = self.plan(keep=["com.example.thirdparty"], remove=["com.example.thirdparty"])
        self.assertNotIn("com.example.thirdparty", plan.packages())
        self.assertIn("com.example.thirdparty", plan.skipped["kept"])

    def test_motorola_rejects_broad_community_selection(self):
        state = dataclasses.replace(self.state,
                                  props={**self.state.props, "ro.product.manufacturer": "motorola"})
        with self.assertRaisesRegex(debloat.PlanError, "--broad"):
            debloat.build_plan(state, self.entries, self.never, broad="oem", uad={})

    def test_motorola_refuses_missing_or_incomplete_dependency_metadata(self):
        state = dataclasses.replace(self.state,
                                  props={**self.state.props, "ro.product.manufacturer": "motorola"})
        with self.assertRaisesRegex(debloat.PlanError, "dependency evidence"):
            debloat.build_plan(state, self.entries, self.never, uad=None)
        uad = {"com.glance.internet": {"dependencies": [], "neededBy": []}}
        with self.assertRaisesRegex(debloat.PlanError, "dependency evidence"):
            debloat.build_plan(state, self.entries, self.never, uad=uad)

    def test_motorola_metadata_requires_classification_and_valid_dependency_names(self):
        state = dataclasses.replace(self.state,
                                  props={**self.state.props, "ro.product.manufacturer": "motorola"})
        bad = {item.package: {"list": "Oem", "removal": "", "dependencies": [], "neededBy": []}
               for item in self.plan().items}
        with self.assertRaisesRegex(debloat.PlanError, "dependency evidence"):
            debloat.build_plan(state, self.entries, self.never, uad=bad)
        for value in bad.values():
            value["removal"] = "Recommended"
            value["neededBy"] = ["not a package"]
        with self.assertRaisesRegex(debloat.PlanError, "dependency evidence"):
            debloat.build_plan(state, self.entries, self.never, uad=bad)

    def test_effective_dependency_subset_is_refused(self):
        state = self.state
        uad = {"com.glance.internet": {"list": "Oem", "removal": "Recommended",
                                        "dependencies": [], "neededBy": ["com.samsung.android.app.tips"]}}
        with self.assertRaisesRegex(debloat.PlanError, "needed by enabled package"):
            debloat._require_effective_dependencies(state, {"com.glance.internet"}, uad)

    def test_dependency_order_disables_dependent_before_its_dependency_and_rejects_cycles(self):
        uad = {
            "com.glance.internet": {"neededBy": ["com.samsung.android.app.tips"]},
            "com.samsung.android.app.tips": {"neededBy": []},
        }
        order = debloat.dependency_safe_order(
            self.state, ["com.glance.internet", "com.samsung.android.app.tips"], uad)
        self.assertEqual(order, ["com.samsung.android.app.tips", "com.glance.internet"])
        uad["com.samsung.android.app.tips"]["neededBy"] = ["com.glance.internet"]
        with self.assertRaisesRegex(debloat.PlanError, "cycle"):
            debloat.dependency_safe_order(
                self.state, ["com.glance.internet", "com.samsung.android.app.tips"], uad)

    def test_broad_uses_community_recommended_only(self):
        uad = {
            "com.oem.unknownthing": {"list": "Oem", "removal": "Recommended", "description": "Some OEM thing\nmore"},
            "com.example.thirdparty": {"list": "Misc", "removal": "Expert", "description": "x"},
            HOME: {"list": "Oem", "removal": "Recommended", "description": "launcher"},
            "com.samsung.android.app.tips": {"list": "Oem", "removal": "Recommended",
                                             "description": "Tips", "neededBy": ["com.oem.unknownthing"]},
        }
        plan = self.plan(broad="oem", uad=uad)
        self.assertIn("com.oem.unknownthing", plan.packages())
        self.assertNotIn("com.example.thirdparty", plan.packages())
        self.assertNotIn(HOME, plan.packages())
        tips = next(i for i in plan.items if i.package == "com.samsung.android.app.tips")
        self.assertEqual(tips.uad_removal, "Recommended")
        self.assertEqual(tips.uad_description, "Tips")
        plan_no_uad = self.plan(broad="oem", uad=None)
        self.assertTrue(any("unavailable" in w for w in plan_no_uad.warnings))

    def test_needed_by_enabled_dependant_refuses_the_whole_plan(self):
        uad = {"com.samsung.android.app.tips": {"list": "Oem", "removal": "Recommended", "description": "Tips",
                                                 "neededBy": ["com.example.thirdparty"]}}
        with self.assertRaisesRegex(debloat.PlanError, "needed by enabled package"):
            self.plan(uad=uad)

    def test_plan_round_trips_through_json(self):
        plan = self.plan(remove=["com.samsung.android.spay"])
        data = json.loads(json.dumps(debloat.plan_to_dict(plan)))
        back = debloat.plan_from_dict(data)
        self.assertEqual(back.packages(), plan.packages())
        self.assertEqual(back.device["serial_hash"], self.state.serial_hash)


class ApplyRestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.record_path = Path(self.tmp.name) / "record.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_apply(self, fake, allow_uninstall=False, remove=()):
        adb = make(fake)
        self.before = {p: dict(s) for p, s in fake.packages.items()}
        state = debloat.probe_device(adb)
        entries = debloat.load_entries(debloat.profile_files("samsung"))
        plan = debloat.build_plan(state, entries, debloat.load_never(), remove=remove)
        record = debloat.apply_plan(adb, plan, state, "plan.json", allow_uninstall, self.record_path)
        return adb, state, plan, record

    def test_apply_disables_records_and_leaves_refusals_alone(self):
        fake = FakeDevice(disabled=["com.facebook.system"], refuse_disable=["com.samsung.android.app.spage"])
        adb, state, plan, record = self.run_apply(fake)
        ok = {a.package for a in record.actions if a.ok}
        self.assertEqual(ok, {"com.samsung.android.rubin.app", "com.samsung.android.app.tips", "com.glance.internet"})
        failed = [a for a in record.actions if not a.ok]
        self.assertEqual([a.package for a in failed], ["com.samsung.android.app.spage"])
        self.assertTrue(fake.packages["com.samsung.android.app.spage"]["enabled"])   # untouched
        self.assertTrue(fake.packages["com.samsung.android.app.spage"]["installed"])
        self.assertFalse(fake.packages["com.glance.internet"]["enabled"])
        self.assertTrue(all(cmd.count("pm ") <= 1 for cmd in fake.log))             # one pm per shell call
        on_disk = json.loads(self.record_path.read_text())
        self.assertEqual(len(on_disk["actions"]), len(record.actions))
        self.assertNotIn("FAKE123", self.record_path.read_text())
        after = debloat.probe_device(adb)
        self.assertEqual(debloat.verify(state, after), [])

    def test_uninstall_fallback_is_refused_by_conservative_policy(self):
        fake = FakeDevice(disabled=["com.facebook.system"], refuse_disable=["com.samsung.android.app.spage"])
        adb = make(fake)
        state = debloat.probe_device(adb)
        entries = debloat.load_entries(debloat.profile_files("samsung"))
        plan = debloat.build_plan(state, entries, debloat.load_never())
        with self.assertRaisesRegex(debloat.PlanError, "uninstall is disabled"):
            debloat.apply_plan(adb, plan, state, "plan.json", True, self.record_path)
        self.assertFalse(any("pm uninstall" in command for command in fake.log))

    def test_restore_from_backup_without_a_record(self):
        fake = FakeDevice(disabled=["com.facebook.system"])
        adb = make(fake)
        state = debloat.probe_device(adb)
        backup = debloat.make_backup(adb, state)
        self.assertIn("settings", backup)
        self.assertIn("com.facebook.system", backup["disabled"])
        # someone disables and user-removes things afterwards
        fake.shell("pm disable-user --user 0 com.glance.internet")
        fake.shell("pm uninstall -k --user 0 com.samsung.android.app.tips")
        now = debloat.probe_device(adb)
        results = debloat.restore_from_backup(adb, backup, now)
        self.assertEqual({r.package for r in results}, {"com.glance.internet", "com.samsung.android.app.tips"})
        self.assertTrue(fake.packages["com.glance.internet"]["enabled"])
        self.assertTrue(fake.packages["com.samsung.android.app.tips"]["installed"])
        self.assertFalse(fake.packages["com.facebook.system"]["enabled"])   # was disabled before: stays

    def test_apply_refuses_plan_from_another_device(self):
        fake = FakeDevice()
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")), debloat.load_never())
        plan.device["serial_hash"] = "000000000000"
        with self.assertRaises(debloat.PlanError):
            debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)

    def test_apply_refuses_missing_hash_firmware_or_invalid_package_before_mutation(self):
        fake = FakeDevice()
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")),
                                  debloat.load_never())
        for mutate in (
                lambda: plan.device.__setitem__("serial_hash", ""),
                lambda: plan.device["firmware"].__setitem__("ro.build.display.id", "other"),
                lambda: plan.items.__setitem__(0, debloat.PlanItem("com.good;id", "junk", "", "test")),
        ):
            plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")),
                                      debloat.load_never())
            mutate()
            with self.assertRaises(debloat.PlanError):
                debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        self.assertFalse(any("pm disable-user" in command for command in fake.log))

    def test_apply_rechecks_protection_live(self):
        """A plan file edited by hand to include the launcher is still refused at apply time."""
        fake = FakeDevice()
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")), debloat.load_never())
        plan.items.append(debloat.PlanItem(HOME, "junk", "edited in", "hand"))
        with self.assertRaisesRegex(debloat.PlanError, "selection"):
            debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        self.assertTrue(fake.packages[HOME]["enabled"])

    def run_live_batch(self, fake, check, interrupt, metadata=None):
        adb = make(fake)
        probe = debloat.probe_device
        state = probe(adb)
        entries = debloat.load_entries(debloat.profile_files(state.oem))
        plan = debloat.build_plan(state, entries, debloat.load_never(), uad=metadata or {})
        record = debloat.Record("now", state.summary(), "plan", False, [
            debloat.Action(pkg, "disable", True, "", True) for pkg in plan.packages()])
        root = self.record_path.parent
        path = root / "input.json"
        debloat.write_json(path, debloat.record_to_dict(record) if check else debloat.plan_to_dict(plan))
        args = argparse.Namespace(record=str(path), plan=str(path), fix=True, yes=False,
                                  dry_run=False, allow_uninstall=False)
        calls = 0

        def live(device):
            nonlocal calls
            calls += 1
            current = probe(device)
            interrupt(calls, current, plan.packages())
            return current

        with mock.patch.object(debloat, "make_adb", return_value=adb), \
                mock.patch.object(debloat, "confirm", return_value=True), \
                mock.patch.object(debloat, "BACKUP_DIR", root), \
                mock.patch.object(debloat.uadlist, "load", return_value=metadata or {}), \
                mock.patch.object(debloat, "probe_device", side_effect=live):
            return (debloat.cmd_check if check else debloat.cmd_apply)(args)

    def test_live_guard_before_first_write(self):
        for check in (False, True):
            for failure in ("home", "missing", "changed"):
                fake = FakeDevice()
                metadata = {}
                if failure == "missing":
                    fake.props["ro.product.manufacturer"] = "motorola"
                    fake.props["ro.product.brand"] = "motorola"
                    metadata = {pkg: {"list": "Oem", "removal": "Recommended",
                                      "dependencies": [], "neededBy": []} for pkg in BASE_PACKAGES}

                def interrupt(n, state, packages):
                    if n == 3:
                        if failure == "home":
                            state.unresolved["home"] = "unreadable"
                        else:
                            state.props["ro.product.manufacturer"] = ""
                            state.props["ro.product.brand"] = "" if failure == "missing" else "Motorola"

                with self.subTest(check=check, failure=failure):
                    with self.assertRaisesRegex(debloat.PlanError, "incomplete|OEM"):
                        self.run_live_batch(fake, check, interrupt, metadata)
                    self.assertFalse(any(c.startswith("pm disable-user") for c in fake.log))

    def test_partial_and_final_failure_recovery(self):
        for failure in ("second", "launcher", "final", "wrong_device"):
            fake = FakeDevice()
            targets = []

            def interrupt(n, state, packages):
                targets[:] = packages
                if failure == "final":
                    if n == 3 + 2 * len(packages):
                        raise debloat.AdbError("final probe failed")
                elif n == 5 and failure == "launcher":
                    state.home = targets[1]
                elif n == 5:
                    state.unresolved["ime"] = "unreadable"
                elif n > 5 and failure == "wrong_device":
                    state.serial_hash = "000000000000"

            with self.subTest(failure=failure), mock.patch("builtins.print") as output:
                self.assertEqual(self.run_live_batch(fake, False, interrupt), 1)
                writes = [c.split()[-1] for c in fake.log if c.startswith("pm disable-user")]
                self.assertEqual(writes, targets if failure == "final" else targets[:1])
                restored = [c.split()[-1] for c in fake.log if c.startswith("pm enable")]
                self.assertEqual(restored, [] if failure == "wrong_device" else writes[::-1])
                path = next(self.record_path.parent.glob("record-*.json"))
                self.assertTrue(debloat.read_json(path)["actions"][0]["changed"])
                if failure == "wrong_device":
                    self.assertIn("Recovery pending", str(output.call_args_list))
                path.unlink()

    def test_refused_dependent_stops_dependency(self):
        pkg = "com.glance.internet"
        dependent = "com.samsung.android.app.tips"
        metadata = {pkg: {"neededBy": [dependent]}, dependent: {"neededBy": []}}
        for check in (False, True):
            fake = FakeDevice(refuse_disable=[dependent])
            with self.subTest(check=check):
                self.assertEqual(self.run_live_batch(fake, check, lambda *args: None, metadata), 1)
                writes = [c.split()[-1] for c in fake.log if c.startswith("pm disable-user")]
                self.assertIn(dependent, writes)
                self.assertNotIn(pkg, writes)

    def test_apply_refuses_target_that_becomes_live_launcher_before_write(self):
        fake = FakeDevice()
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")), debloat.load_never())
        real_probe = debloat.probe_device
        calls = 0
        def live_launcher(device):
            nonlocal calls
            calls += 1
            if calls == 1:
                fake.home_response = (0, "com.glance.internet/.LiveLauncher\n")
            return real_probe(device)
        try:
            debloat.probe_device = live_launcher
            with self.assertRaisesRegex(debloat.PlanError, "live conservative policy"):
                debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        finally:
            debloat.probe_device = real_probe
        self.assertFalse(any(command.startswith("pm disable-user") for command in fake.log))

    def test_apply_rechecks_holder_with_diagnostic_word_in_package_name(self):
        errorfree = "com.example.errorfree"
        fake = FakeDevice(
            packages=BASE_PACKAGES + [errorfree],
            role_responses={"android.app.role.SMS": (0, errorfree + "\n")},
            settings={"sms_default_application": (0, SMS + "\n")},
        )
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, [], debloat.load_never())
        plan.items.append(debloat.PlanItem(errorfree, "junk", "edited in", "hand"))
        with self.assertRaisesRegex(debloat.PlanError, "selection"):
            debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        self.assertTrue(fake.packages[errorfree]["enabled"])

    def test_coloros_silent_refusal_is_a_failure_not_a_success(self):
        """OxygenOS 16 answers `pm disable-user` on its store with 'new state: default', exit 0."""
        fake = FakeDevice(refuse_disable=["com.samsung.android.app.spage"], refuse_style="coloros")
        adb, state, plan, record = self.run_apply(fake)
        spage = next(a for a in record.actions if a.package == "com.samsung.android.app.spage")
        self.assertFalse(spage.ok)
        self.assertEqual(spage.method, "disable")
        self.assertIn("new state: default", spage.output)
        self.assertTrue(fake.packages["com.samsung.android.app.spage"]["enabled"])
        self.assertEqual(debloat.drift(record, debloat.probe_device(adb)), [])   # a failed action is not drift

    def test_apply_keeps_confirmed_change_undoable_when_role_verification_fails(self):
        fake = FakeDevice()
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")), debloat.load_never())
        real_probe = debloat.probe_device
        def changed_probe(device):
            if not fake.packages["com.glance.internet"]["enabled"]:
                fake.home_response = (0, "com.changed.home/.Launcher\n")
            return real_probe(device)
        try:
            debloat.probe_device = changed_probe
            record = debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        finally:
            debloat.probe_device = real_probe
        action = next(a for a in record.actions if a.package == "com.glance.internet")
        self.assertTrue(action.ok)
        self.assertIn("state verification failed", action.output)
        debloat.restore_record(adb, record)
        self.assertTrue(fake.packages["com.glance.internet"]["enabled"])

    def test_apply_stops_and_recovers_when_success_text_does_not_match_state(self):
        fake = FakeDevice(pretend_disable=["com.glance.internet"])
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")),
                                  debloat.load_never())
        record = debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        first = record.actions[0]
        self.assertTrue(first.diverged)
        self.assertFalse(first.changed)
        self.assertEqual([cmd for cmd in fake.log if cmd.startswith("pm disable-user")],
                         ["pm disable-user --user 0 com.glance.internet"])

    def test_restore_recovers_a_confirmed_change_even_when_the_command_reported_refusal(self):
        fake = FakeDevice(refuse_disable=["com.glance.internet"])
        adb = make(fake)
        state = debloat.probe_device(adb)
        plan = debloat.build_plan(state, debloat.load_entries(debloat.profile_files("samsung")),
                                  debloat.load_never())
        original = fake.shell
        def misleading(command):
            code, output = original(command)
            if command.endswith("com.glance.internet") and command.startswith("pm disable-user"):
                fake.packages["com.glance.internet"]["enabled"] = False
            return code, output
        fake.shell = misleading
        record = debloat.apply_plan(adb, plan, state, "plan.json", False, self.record_path)
        first = record.actions[0]
        self.assertTrue(first.changed)
        self.assertTrue(first.diverged)
        debloat.restore_record(adb, record)
        self.assertTrue(fake.packages["com.glance.internet"]["enabled"])

    def test_restore_rejects_success_text_when_package_is_absent_after_enable(self):
        fake = FakeDevice(disabled=["com.glance.internet"])
        original = fake.shell
        def missing_after_enable(command):
            result = original(command)
            if command.startswith("pm enable"):
                fake.packages["com.glance.internet"]["installed"] = False
            return result
        fake.shell = missing_after_enable
        record = debloat.Record("now", debloat.probe_device(make(fake)).summary(), "plan", False,
                                [debloat.Action("com.glance.internet", "disable", True, "", True)])
        result = debloat.restore_record(make(fake), record)[0]
        self.assertFalse(result.ok)
        self.assertIn("package absent", result.output)

    def test_check_detects_drift_after_update(self):
        fake = FakeDevice()
        adb, state, plan, record = self.run_apply(fake)
        self.assertEqual(debloat.drift(record, debloat.probe_device(adb)), [])
        fake.shell("pm enable --user 0 com.glance.internet")    # "firmware update"
        undone = debloat.drift(record, debloat.probe_device(adb))
        self.assertEqual([a.package for a in undone], ["com.glance.internet"])

    def test_check_fix_rejects_success_text_when_the_package_stays_enabled(self):
        fake = FakeDevice()
        adb, state, plan, record = self.run_apply(fake)
        fake.shell("pm enable --user 0 com.glance.internet")
        fake.pretend_disable.add("com.glance.internet")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record.json"
            debloat.write_json(path, debloat.record_to_dict(record))
            args = argparse.Namespace(record=str(path), fix=True, yes=True, serial=None, adb=None)
            with mock.patch.object(debloat, "make_adb", return_value=adb):
                self.assertEqual(debloat.cmd_check(args), 1)
        self.assertTrue(fake.packages["com.glance.internet"]["enabled"])


class ListFileTests(unittest.TestCase):
    def test_bundled_lists_parse_and_do_not_overlap_never(self):
        never = debloat.load_never()
        entries = debloat.load_all_entries()
        self.assertGreater(len(entries), 100)
        for entry in entries:
            self.assertIsNone(debloat.matches_never(entry.package, never),
                              f"{entry.package} is both listed and protected")
        seen = set()
        for entry in entries:
            self.assertNotIn(entry.package, seen, f"{entry.package} listed twice")
            seen.add(entry.package)

    def test_parse_rejects_bad_lines(self):
        with self.assertRaises(ValueError):
            debloat.parse_list("com.foo | nonsense | x", "t")
        with self.assertRaises(ValueError):
            debloat.parse_list("not a package!! | ads", "t")
        entries = debloat.parse_list("# comment\n\ncom.foo | ads | note # trailing\ncom.bar\n", "t")
        self.assertEqual([(e.package, e.category, e.note) for e in entries],
                         [("com.foo", "ads", "note"), ("com.bar", "junk", "")])

    def test_never_patterns_glob(self):
        patterns = debloat.parse_patterns("com.android.providers.*\n*knox*\nandroid\n", "t")
        self.assertEqual(debloat.matches_never("com.android.providers.media", patterns), "com.android.providers.*")
        self.assertEqual(debloat.matches_never("com.samsung.knox.securefolder", patterns), "*knox*")
        self.assertEqual(debloat.matches_never("android", patterns), "android")
        self.assertIsNone(debloat.matches_never("com.glance.internet", patterns))


class WifiConnectTests(unittest.TestCase):
    MDNS = ("List of discovered mdns services\n"
            "adb-31b2a9b0-WmQRU8\t_adb-tls-pairing._tcp\t192.168.29.40:41123\n"
            "adb-31b2a9b0-WmQRU8\t_adb-tls-connect._tcp\t192.168.29.40:39477\n")

    def test_parse_mdns_services(self):
        found = debloat.parse_mdns_services(self.MDNS)
        self.assertEqual(found, {"pairing": ["192.168.29.40:41123"], "connect": ["192.168.29.40:39477"]})
        self.assertEqual(debloat.parse_mdns_services("List of discovered mdns services\n"),
                         {"pairing": [], "connect": []})

    def test_connect_discover_pairs_then_connects(self):
        calls = []

        def fake_runner(args):
            calls.append(list(args))
            if args[:2] == ["mdns", "services"]:
                return 0, self.MDNS
            if args[0] == "pair":
                return 0, f"Successfully paired to {args[1]} [guid=adb-31b2a9b0-WmQRU8]\n"
            if args[0] == "connect":
                return 0, f"connected to {args[1]}\n"
            return 1, "unexpected"

        import contextlib
        import io
        buf = io.StringIO()
        real_adb = debloat.Adb
        debloat.Adb = lambda serial=None, adb_path=None, runner=None: real_adb(serial=serial, runner=fake_runner)
        try:
            with contextlib.redirect_stdout(buf):
                rc = debloat.main(["connect", "--discover", "--code", "164199"])
        finally:
            debloat.Adb = real_adb
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn(["pair", "192.168.29.40:41123", "164199"], calls)
        self.assertIn(["connect", "192.168.29.40:39477"], calls)
        self.assertIn("--serial 192.168.29.40:39477", buf.getvalue())

    def test_two_listings_of_one_wifi_phone_ask_for_serial(self):
        def runner(args):
            return 0, ("List of devices attached\n"
                       "192.168.29.40:39477    device product:CPH2487 model:CPH2487 device:OP5961L1 transport_id:2\n"
                       "adb-31b2a9b0-WmQRU8._adb-tls-connect._tcp device product:CPH2487 model:CPH2487 device:OP5961L1 transport_id:1\n")
        with self.assertRaises(debloat.AdbError) as ctx:
            debloat.select_device(debloat.Adb(runner=runner))
        self.assertIn("--serial <ip:port>", str(ctx.exception))


class CliTests(unittest.TestCase):
    def run_cli(self, fake, argv):
        import contextlib
        import io
        buf = io.StringIO()
        real_adb = debloat.Adb
        debloat.Adb = lambda serial=None, adb_path=None, runner=None: real_adb(serial=serial, runner=fake)
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = debloat.main(argv)
        finally:
            debloat.Adb = real_adb
        return rc, buf.getvalue()

    def test_cli_plan_dry_run_apply_restore_check(self):
        fake = FakeDevice(disabled=["com.facebook.system"], refuse_disable=["com.samsung.android.app.spage"])
        with tempfile.TemporaryDirectory() as tmp:
            old_backup_dir = debloat.BACKUP_DIR
            debloat.BACKUP_DIR = Path(tmp)
            try:
                out = Path(tmp) / "plan.json"
                rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(out), "--remove", "com.samsung.android.spay"])
                self.assertEqual(rc, 0, text)
                data = json.loads(out.read_text())
                planned = [i["package"] for i in data["items"]]
                self.assertIn("com.glance.internet", planned)
                self.assertIn("com.samsung.android.spay", planned)
                self.assertIn("Bixby Voice", text)                      # still a question

                rc, text = self.run_cli(fake, ["apply", "--plan", str(out), "--dry-run"])
                self.assertEqual(rc, 0, text)
                self.assertTrue(fake.packages["com.glance.internet"]["enabled"])   # dry run changed nothing

                rc, text = self.run_cli(fake, ["apply", "--plan", str(out)])      # no --yes, no tty
                self.assertEqual(rc, 2, text)
                self.assertTrue(fake.packages["com.glance.internet"]["enabled"])

                rc, text = self.run_cli(fake, ["apply", "--plan", str(out), "--yes"])
                self.assertEqual(rc, 0, text)
                self.assertFalse(fake.packages["com.glance.internet"]["enabled"])
                self.assertFalse(fake.packages["com.samsung.android.spay"]["enabled"])
                self.assertTrue(fake.packages["com.samsung.android.app.spage"]["enabled"])   # refused, reported
                self.assertNotIn("pm uninstall", text)
                self.assertIn("Verified", text)
                backups = sorted(Path(tmp).glob("backup-*.json"))
                records = sorted(Path(tmp).glob("record-*.json"))
                self.assertEqual(len(backups), 1)
                self.assertEqual(len(records), 1)

                fake.shell("pm enable --user 0 com.glance.internet")           # "firmware update"
                rc, text = self.run_cli(fake, ["check", "--record", str(records[0])])
                self.assertEqual(rc, 1, text)
                rc, text = self.run_cli(fake, ["check", "--record", str(records[0]), "--fix", "--yes"])
                self.assertEqual(rc, 0, text)
                self.assertFalse(fake.packages["com.glance.internet"]["enabled"])

                rc, text = self.run_cli(fake, ["restore", "--record", str(records[0])])
                self.assertEqual(rc, 0, text)
                self.assertTrue(fake.packages["com.glance.internet"]["enabled"])
                self.assertTrue(fake.packages["com.samsung.android.spay"]["enabled"])
                self.assertFalse(fake.packages["com.facebook.system"]["enabled"])  # was disabled before us
            finally:
                debloat.BACKUP_DIR = old_backup_dir

    def test_android10_cli_apply_verifies_real_holders_and_restores(self):
        fake = FakeDevice(
            props=ANDROID10_PROPS,
            roles="unknown_command",
            settings={"dialer_default_application": (0, DIALER + "\n")},
        )
        with tempfile.TemporaryDirectory() as tmp:
            old_backup_dir = debloat.BACKUP_DIR
            debloat.BACKUP_DIR = Path(tmp)
            try:
                plan_path = Path(tmp) / "android10-plan.json"
                rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(plan_path)])
                self.assertEqual(rc, 0, text)

                rc, text = self.run_cli(fake, ["apply", "--plan", str(plan_path), "--yes"])
                self.assertEqual(rc, 0, text)
                self.assertIn("Verified", text)
                self.assertFalse(fake.packages["com.glance.internet"]["enabled"])
                self.assertTrue(fake.packages[SMS]["enabled"])
                self.assertTrue(fake.packages[DIALER]["enabled"])

                record = next(Path(tmp).glob("record-*.json"))
                rc, text = self.run_cli(fake, ["restore", "--record", str(record)])
                self.assertEqual(rc, 0, text)
                self.assertTrue(fake.packages["com.glance.internet"]["enabled"])
            finally:
                debloat.BACKUP_DIR = old_backup_dir

    def test_inconclusive_role_fallback_blocks_apply_before_any_mutation(self):
        for fallback in ("", "null\n", "nullXYZ\n"):
            with self.subTest(fallback=repr(fallback)), tempfile.TemporaryDirectory() as tmp:
                fake = FakeDevice(
                    props=ANDROID10_PROPS,
                    role_responses={
                        "android.app.role.SMS": (255, "Unknown command: get-role-holders\n"),
                        "android.app.role.DIALER": (0, "com.not.installed\n"),
                    },
                    settings={
                        "sms_default_application": (0, fallback),
                        "dialer_default_application": (0, fallback),
                    },
                )
                old_backup_dir = debloat.BACKUP_DIR
                debloat.BACKUP_DIR = Path(tmp)
                try:
                    plan_path = Path(tmp) / "incomplete-plan.json"
                    rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(plan_path)])
                    self.assertEqual(rc, 0, text)
                    mutations_before = [cmd for cmd in fake.log if cmd.startswith("pm disable-user")]

                    rc, text = self.run_cli(fake, ["apply", "--plan", str(plan_path), "--yes"])
                    self.assertEqual(rc, 1, text)
                    self.assertIn("essential device protection state is incomplete", text)
                    mutations_after = [cmd for cmd in fake.log if cmd.startswith("pm disable-user")]
                    self.assertEqual(mutations_after, mutations_before)
                    self.assertTrue(fake.packages["com.glance.internet"]["enabled"])
                finally:
                    debloat.BACKUP_DIR = old_backup_dir

    def test_separator_only_role_uses_valid_fallback(self):
        fake = FakeDevice(
            props=ANDROID10_PROPS,
            role_responses={"android.app.role.SMS": (0, "; ;\n")},
            settings={"sms_default_application": (0, SMS + "\n")},
        )
        state = debloat.probe_device(make(fake))
        self.assertEqual(state.roles["android.app.role.SMS"], [SMS])
        self.assertNotIn("role:android.app.role.SMS", state.unresolved)

    def test_separator_only_role_with_inconclusive_fallback_blocks_apply_before_mutation(self):
        fake = FakeDevice(
            props=ANDROID10_PROPS,
            role_responses={"android.app.role.SMS": (0, "; ;\n")},
            settings={"sms_default_application": (0, "null\n")},
        )
        with tempfile.TemporaryDirectory() as tmp:
            old_backup_dir = debloat.BACKUP_DIR
            debloat.BACKUP_DIR = Path(tmp)
            try:
                plan_path = Path(tmp) / "separator-plan.json"
                rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(plan_path)])
                self.assertEqual(rc, 0, text)
                rc, text = self.run_cli(fake, ["apply", "--plan", str(plan_path), "--yes"])
                self.assertEqual(rc, 1, text)
                self.assertIn("essential device protection state is incomplete", text)
                self.assertNotIn("Verified", text)
                self.assertFalse(any(cmd.startswith("pm disable-user") for cmd in fake.log))
            finally:
                debloat.BACKUP_DIR = old_backup_dir

    def test_ambiguous_home_revalidation_blocks_apply_before_any_mutation(self):
        for components in (("com.glance.internet", HOME), (HOME, "com.glance.internet")):
            with self.subTest(components=components), tempfile.TemporaryDirectory() as tmp:
                fake = FakeDevice(props=ANDROID10_PROPS)
                old_backup_dir = debloat.BACKUP_DIR
                debloat.BACKUP_DIR = Path(tmp)
                try:
                    plan_path = Path(tmp) / "ambiguous-home-plan.json"
                    rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(plan_path)])
                    self.assertEqual(rc, 0, text)
                    fake.home_response = (
                        0, "\n".join(f"{package}/.Launcher" for package in components) + "\n")
                    before = [cmd for cmd in fake.log if cmd.startswith("pm disable-user")]
                    rc, text = self.run_cli(fake, ["apply", "--plan", str(plan_path), "--yes"])
                    self.assertEqual(rc, 1, text)
                    self.assertIn("essential device protection state is incomplete", text)
                    self.assertNotIn("Verified", text)
                    self.assertEqual([cmd for cmd in fake.log if cmd.startswith("pm disable-user")], before)
                    self.assertTrue(fake.packages["com.glance.internet"]["enabled"])
                finally:
                    debloat.BACKUP_DIR = old_backup_dir

    def test_unknown_role_uses_fallback_or_blocks_apply_before_mutation(self):
        for role, holder, setting in (
                ("android.app.role.SMS", SMS, "sms_default_application"),
                ("android.app.role.DIALER", DIALER, "dialer_default_application")):
            for fallback, should_succeed in ((holder + "\n", True), ("null\n", False)):
                with self.subTest(role=role, fallback=repr(fallback)), tempfile.TemporaryDirectory() as tmp:
                    fake = FakeDevice(props=ANDROID10_PROPS)
                    old_backup_dir = debloat.BACKUP_DIR
                    debloat.BACKUP_DIR = Path(tmp)
                    try:
                        plan_path = Path(tmp) / "unknown-role-plan.json"
                        rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(plan_path)])
                        self.assertEqual(rc, 0, text)

                        fake.role_responses[role] = (0, "uNkNoWn\n")
                        fake.settings[setting] = (0, fallback)
                        state = debloat.probe_device(make(fake))
                        if should_succeed:
                            self.assertEqual(state.roles[role], [holder])
                            self.assertNotIn(f"role:{role}", state.unresolved)
                        else:
                            self.assertIn(f"role:{role}", state.unresolved)

                        before = [cmd for cmd in fake.log if cmd.startswith("pm disable-user")]
                        rc, text = self.run_cli(fake, ["apply", "--plan", str(plan_path), "--yes"])
                        if should_succeed:
                            self.assertEqual(rc, 0, text)
                            self.assertIn("Verified", text)
                        else:
                            self.assertEqual(rc, 1, text)
                            self.assertIn("essential device protection state is incomplete", text)
                            self.assertNotIn("Verified", text)
                            self.assertEqual([cmd for cmd in fake.log if cmd.startswith("pm disable-user")], before)
                            self.assertTrue(fake.packages["com.glance.internet"]["enabled"])
                    finally:
                        debloat.BACKUP_DIR = old_backup_dir

    def test_partial_sms_or_dialer_holder_stays_protected_and_blocks_apply(self):
        for role, holder, setting, fallback in (
                ("android.app.role.SMS", SMS, "sms_default_application", DIALER),
                ("android.app.role.DIALER", DIALER, "dialer_default_application", SMS)):
            for suffix in ("com.example.missing", "ErRoR: service unavailable",
                           "com.example.errorfree/"):
                with self.subTest(role=role, suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                    fake = FakeDevice(props=ANDROID10_PROPS)
                    old_backup_dir = debloat.BACKUP_DIR
                    debloat.BACKUP_DIR = Path(tmp)
                    try:
                        plan_path = Path(tmp) / "partial-role-plan.json"
                        rc, text = self.run_cli(fake, ["plan", "--no-uad", "--out", str(plan_path)])
                        self.assertEqual(rc, 0, text)

                        separator = "\n" if suffix.startswith("ErRoR:") else ";"
                        fake.role_responses[role] = (0, f"{holder}{separator}{suffix}\n")
                        fake.settings[setting] = (0, fallback + "\\n")
                        partial = debloat.probe_device(make(fake))
                        self.assertEqual(partial.roles[role], [holder])
                        self.assertIn(f"role:{role}", partial.unresolved)
                        self.assertIn(holder, debloat.protected_packages(partial, debloat.load_never()))

                        mutations_before = [cmd for cmd in fake.log if cmd.startswith("pm disable-user")]
                        rc, text = self.run_cli(fake, ["apply", "--plan", str(plan_path), "--yes"])
                        self.assertEqual(rc, 1, text)
                        self.assertIn("essential device protection state is incomplete", text)
                        self.assertNotIn("Verified", text)
                        self.assertEqual([cmd for cmd in fake.log if cmd.startswith("pm disable-user")],
                                         mutations_before)
                        self.assertTrue(fake.packages[holder]["enabled"])
                    finally:
                        debloat.BACKUP_DIR = old_backup_dir

    def test_confirmation_eof_is_a_deterministic_refusal(self):
        class EofTty:
            def isatty(self):
                return True

        with mock.patch("sys.stdin", EofTty()), mock.patch("builtins.input", side_effect=EOFError):
            self.assertFalse(debloat.confirm("Proceed?"))

    def test_cli_reports_missing_adb_cleanly(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = debloat.main(["--adb", "/nonexistent/adb", "probe"])
        self.assertEqual(rc, 1)
        self.assertIn("adb was not found", err.getvalue())


if __name__ == "__main__":
    unittest.main()
