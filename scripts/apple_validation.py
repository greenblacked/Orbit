#!/usr/bin/env python3
"""Validate a released Apple build in Xcode's Simulator and write Orbit result files.

Runs on a GitHub macOS runner (the **Apple validation** workflow). For one platform it reads
the devices in ``scripts/apple_validation_targets.json``, takes the released version and build
of each family from the releases snapshot (``src/data/releases.json``), makes sure the
Simulator runtime for that version is installed (asking ``xcodebuild`` to download it when it
is not), and for each device creates a simulator of that model, boots it, reads the build the
running system reports, opens Settings, takes a screenshot and looks for crash reports. The
macOS platform has no simulator: it only compares the runner's own macOS build with the
released one.

A simulator is not the device. Installing the update, Face ID and Touch ID, cellular,
Bluetooth, Apple Pay, an iCloud account and battery behaviour cannot be exercised here, so
every result carries one check for the physical device that is always ``untested``, and a
result is at best ``warn``: simulator evidence only. A check that could not run (no runtime
for the version, no simulator of the model) is ``untested`` with the reason, never ``pass``.

It writes, under ``--out``: ``results/apple/<family>/<build>.json`` or
``results/apple/<family>/<build>/<device-slug>.json`` in the format ``results/README.md``
describes (per device where ``src/data/devices.json`` lists the family and major),
``screenshots/<family>-<device-slug>.png`` and ``summary.md``. It changes nothing in the
repository; a result reaches ``results/`` only through a pull request.

Text that comes back from a tool is trimmed, stripped of control characters and written
``: :`` for ``::`` before it is logged or stored. Standard library only.

Only a simulator that refuses to boot, or Settings that refuses to open, is a ``fail``. A
tool that is missing or runs out of time, a screenshot that cannot be taken and a runtime
that cannot be downloaded are the runner's trouble and are recorded as ``untested`` or
``warn``. Each result is written the moment it is complete, so a job that is cancelled keeps
what it finished.

Exit status: 0 when no result failed, 1 when one did, 2 when the arguments, the targets file
or the snapshot are invalid. A family the given version was not released for, and a version
Apple released under two builds when the runner has neither, get a line in the summary and
no result; that is not an error.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_TARGETS = HERE / "apple_validation_targets.json"
DEFAULT_SNAPSHOT = ROOT / "src" / "data" / "releases.json"
DEFAULT_DEVICES = ROOT / "src" / "data" / "devices.json"

LOG = logging.getLogger("apple_validation")

VENDOR = "apple"
# A job validates one platform. The iOS Simulator runtime runs both iPhone and iPad models.
PLATFORM_FAMILIES = {
    "iOS": ("iOS", "iPadOS"),
    "watchOS": ("watchOS",),
    "tvOS": ("tvOS",),
    "macOS": ("macOS",),
}
FAMILY_PLATFORM = {f: p for p, families in PLATFORM_FAMILIES.items() for f in families}
SETTINGS_APP = {
    "iOS": "com.apple.Preferences",
    "watchOS": "com.apple.NanoSettings",
    "tvOS": "com.apple.TVSettings",
}

XCRUN = "/usr/bin/xcrun"
XCODEBUILD = "/usr/bin/xcodebuild"
SW_VERS = "/usr/bin/sw_vers"

MAX_TARGETS = 40
MAX_SIMULATOR_NAMES = 5
MAX_DETAIL = 300
MAX_JSON_BYTES = 16 * 1024 * 1024
MIN_SCREENSHOT_BYTES = 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CRASH_SCAN_BYTES = 256 * 1024
MAX_CRASH_NAMES = 5

# Exit statuses run_command gives a tool that did not run to an end, after the shell's own.
EXIT_TIMEOUT = 124
EXIT_NOT_RUN = 126
EXIT_MISSING = 127

SHORT_TIMEOUT = 120  # seconds for a simctl call that should answer at once
GETENV_TIMEOUT = 30  # seconds; the runtime's listing gives the build when this gets no answer
DEFAULT_BOOT_TIMEOUT = 600
DEFAULT_DOWNLOAD_TIMEOUT = 2400
DEFAULT_SETTLE = 10.0  # seconds Settings stays open before the screenshot and the crash check

VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){0,3}$")
BUILD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ().,+-]{0,79}$")
UDID_RE = re.compile(r"\b[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\b")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
DEVELOPER_DIR_RE = re.compile(r"^/Applications/Xcode[A-Za-z0-9_.-]{0,40}\.app/Contents/Developer$")
RUN_ID_RE = re.compile(r"^[0-9]{1,20}$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/([A-Za-z0-9_.-]{1,100})$")

TARGET_KEYS = {"family", "device", "simulator"}

CHECK_RUNTIME = "Simulator runtime for the released version is installed on the GitHub runner"
CHECK_MODEL = "Simulator of this model is created on the runtime"
CHECK_BOOT = "System boots and finishes startup"
CHECK_BUILD = "Running system reports the released build"
CHECK_SETTINGS = "Settings opens"
CHECK_SCREENSHOT = "Screenshot of the running system is captured"
CHECK_CRASHES = "No simulator crash reports during the run"
CHECK_PHYSICAL = (
    "Physical device: installing the update, Face ID or Touch ID, cellular, Wi-Fi, "
    "Bluetooth, Apple Pay, iCloud account, battery and heat"
)
CHECK_MAC_RUNNER = "GitHub macOS runner runs the released build"
CHECK_MAC_PHYSICAL = (
    "Physical Mac: installing the update, Touch ID, Wi-Fi, Bluetooth, Apple Pay, "
    "iCloud account, battery and heat"
)
PHYSICAL_DETAIL = "Simulator evidence only; not validated on the physical device"
MAC_PHYSICAL_DETAIL = "GitHub runner evidence only; not validated on the physical Mac"
SIMULATOR_CHECKS = (
    CHECK_MODEL,
    CHECK_BOOT,
    CHECK_BUILD,
    CHECK_SETTINGS,
    CHECK_SCREENSHOT,
    CHECK_CRASHES,
)


class ConfigError(Exception):
    """The arguments, the targets file or the snapshot cannot be used."""


@dataclass(frozen=True)
class Completed:
    code: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def tooling(self) -> bool:
        """The tool was missing, could not be started or ran out of time: nothing was learned."""
        return self.code in (EXIT_TIMEOUT, EXIT_NOT_RUN, EXIT_MISSING)

    @property
    def said(self) -> str:
        """What the tool printed, for a detail line: stderr first, since that is the error."""
        return clean(self.err) or clean(self.out) or f"exit status {self.code}"


@dataclass(frozen=True)
class Target:
    family: str
    device: str
    simulator: tuple[str, ...]


@dataclass(frozen=True)
class Release:
    family: str
    version: str
    build: str
    builds: tuple[str, ...] = ()  # every public build of the version, sorted; usually one
    prereleases: tuple[str, ...] = ()  # beta and RC builds of the version, never run as it

    def __post_init__(self) -> None:
        if not self.builds:
            object.__setattr__(self, "builds", (self.build,))


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str = ""

    def document(self, prefix: str = "") -> dict[str, str]:
        doc = {"name": f"{prefix}{self.name}", "status": self.status}
        if self.detail:
            doc["detail"] = self.detail
        return doc


@dataclass
class Outcome:
    """What one device's run produced: its checks and the simulator model that ran them."""

    target: Target
    checks: list[Check] = field(default_factory=list)
    simulator: str = ""


Runner = Callable[[list[str], float, "dict[str, str] | None"], Completed]


def clean(value: object, limit: int = MAX_DETAIL) -> str:
    """One trimmed line of printable text, safe to log on a runner and to store in a result."""
    text = "".join(" " if unicodedata.category(ch)[0] in "CZ" else ch for ch in str(value))
    text = " ".join(text.split()).replace("::", ": :").replace("##[", "# #[")
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def run_command(argv: list[str], timeout: float, env: dict[str, str] | None = None) -> Completed:
    """Run one fixed command with no shell; a missing tool or a timeout is an exit status."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv built in this file, no shell
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
        )
    except FileNotFoundError:
        return Completed(EXIT_MISSING, "", f"{argv[0]} is not installed")
    except subprocess.TimeoutExpired:
        return Completed(EXIT_TIMEOUT, "", f"timed out after {timeout:.0f} seconds")
    except OSError as error:
        return Completed(EXIT_NOT_RUN, "", f"{argv[0]} could not be run: {error}")
    return Completed(done.returncode, done.stdout or "", done.stderr or "")


class Xcode:
    """The Apple command line tools, with one place to pick the Xcode and to fake them."""

    def __init__(self, run: Runner | None = None, developer_dir: str | None = None) -> None:
        self._run = run or run_command
        self._env: dict[str, str] | None = None
        if developer_dir:
            if not DEVELOPER_DIR_RE.fullmatch(developer_dir):
                raise ConfigError(
                    "--developer-dir must look like /Applications/Xcode_27.3.app/Contents/Developer"
                )
            self._env = {**os.environ, "DEVELOPER_DIR": developer_dir}

    def call(self, argv: list[str], timeout: float = SHORT_TIMEOUT) -> Completed:
        LOG.debug("run: %s", clean(" ".join(argv)))
        done = self._run(argv, timeout, self._env)
        if not done.ok:
            LOG.info("%s exited %d: %s", clean(" ".join(argv[:4])), done.code, done.said)
        return done

    def simctl(self, *args: str, timeout: float = SHORT_TIMEOUT) -> Completed:
        return self.call([XCRUN, "simctl", *args], timeout)

    def version(self) -> str:
        """``27.3 (24C100)`` from ``xcodebuild -version``, or an empty string."""
        done = self.call([XCODEBUILD, "-version"])
        if not done.ok:
            return ""
        number = re.search(r"^Xcode ([0-9][0-9A-Za-z.]{0,15})$", done.out, flags=re.MULTILINE)
        build = re.search(r"^Build version ([0-9A-Za-z]{1,16})$", done.out, flags=re.MULTILINE)
        if not number:
            return ""
        return f"{number.group(1)} ({build.group(1)})" if build else number.group(1)

    def runtimes(self) -> list[dict]:
        done = self.simctl("list", "runtimes", "--json")
        if not done.ok or len(done.out) > MAX_JSON_BYTES:
            return []
        try:
            listed = json.loads(done.out).get("runtimes")
        except (ValueError, AttributeError):
            return []
        return [r for r in listed if isinstance(r, dict)] if isinstance(listed, list) else []

    def device_state(self, udid: str) -> str:
        """``Booted``, ``Shutdown`` and so on for one simulator, or an empty string."""
        done = self.simctl("list", "devices", "--json")
        if not done.ok or len(done.out) > MAX_JSON_BYTES:
            return ""
        try:
            listed = json.loads(done.out).get("devices")
        except (ValueError, AttributeError):
            return ""
        if not isinstance(listed, dict):
            return ""
        for devices in listed.values():
            for device in devices if isinstance(devices, list) else []:
                if isinstance(device, dict) and device.get("udid") == udid:
                    return clean(device.get("state", ""), 40)
        return ""

    def download_platform(self, platform: str, version: str, timeout: float) -> Completed:
        return self.call(
            [XCODEBUILD, "-downloadPlatform", platform, "-buildVersion", version], timeout
        )


# --- configuration ---------------------------------------------------------------------


def version_key(version: str) -> tuple[int, ...]:
    """``27.3`` and ``27.3.0`` compare equal: trailing zero components are dropped."""
    parts = [int(p) for p in version.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def device_slug(name: str) -> str:
    """The file name ``scripts/check_results.py`` expects for a device."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def read_json(path: Path, what: str) -> object:
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            raise ConfigError(f"{what} is too large: {path}")
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigError(f"{what} cannot be read: {path}: {error}") from error


def validate_targets(doc: object) -> list[str]:
    """Every problem in a targets document; an empty list means it can be used."""
    if not isinstance(doc, dict) or set(doc) != {"schema", "targets"} or doc["schema"] != 1:
        return ['the file must be {"schema": 1, "targets": [...]}']
    targets = doc["targets"]
    if not isinstance(targets, list) or not targets:
        return ["targets must be a non-empty list"]
    if len(targets) > MAX_TARGETS:
        return [f"targets must have at most {MAX_TARGETS} entries"]
    found: list[str] = []
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(targets):
        where = f"targets[{index}]"
        if not isinstance(entry, dict) or not set(entry) <= TARGET_KEYS:
            found.append(f"{where}: an object with family, device and simulator only")
            continue
        family, device = entry.get("family"), entry.get("device")
        if family not in FAMILY_PLATFORM:
            found.append(f"{where}: family must be one of {', '.join(sorted(FAMILY_PLATFORM))}")
            continue
        if not isinstance(device, str) or not DEVICE_RE.fullmatch(device):
            found.append(f"{where}: device must be a plain name of at most 80 characters")
            continue
        if (family, device) in seen:
            found.append(f"{where}: {family} {device} is listed twice")
        seen.add((family, device))
        names = entry.get("simulator")
        if family == "macOS":
            if names is not None:
                found.append(f"{where}: a macOS target takes no simulator")
            continue
        if (
            not isinstance(names, list)
            or not 0 < len(names) <= MAX_SIMULATOR_NAMES
            or not all(isinstance(n, str) and DEVICE_RE.fullmatch(n) for n in names)
            or len({n.casefold() for n in names}) != len(names)
        ):
            found.append(
                f"{where}: simulator must list 1 to {MAX_SIMULATOR_NAMES} distinct model names"
            )
    return found


def load_targets(path: Path) -> list[Target]:
    doc = read_json(path, "the targets file")
    found = validate_targets(doc)
    if found:
        raise ConfigError(f"{path}: " + "; ".join(found))
    return [
        Target(t["family"], t["device"], tuple(t.get("simulator") or ())) for t in doc["targets"]
    ]


def released(snapshot: object, family: str, version: str | None) -> Release | None:
    """The public release of ``family`` to validate: ``version``, or the newest one.

    Only a row the snapshot lists as ``stage: release`` counts, so a beta or a release
    candidate can never be validated into a result (ADR 0005). ``None`` when the snapshot
    lists no such release. Apple sometimes ships one version under two builds; ``builds``
    then holds both and ``settle_build`` picks the one that was actually run.
    ``prereleases`` holds the beta and RC builds the snapshot lists under the same version,
    so ``find_runtime`` never runs one of them as the release.
    """
    rows = snapshot.get("releases") if isinstance(snapshot, dict) else None
    if not isinstance(rows, list):
        raise ConfigError("the releases snapshot has no releases list")
    wanted = version_key(version) if version else None
    found: dict[tuple[int, ...], tuple[str, set[str]]] = {}
    early: dict[tuple[int, ...], set[str]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("vendor") != VENDOR or row.get("family") != family:
            continue
        number, build = row.get("version"), row.get("build")
        if not isinstance(number, str) or not VERSION_RE.fullmatch(number):
            continue
        if not isinstance(build, str) or not BUILD_RE.fullmatch(build):
            continue
        key = version_key(number)
        if wanted is not None and key != wanted:
            continue
        if row.get("stage") == "release":
            found.setdefault(key, (number, set()))[1].add(build)
        else:
            early.setdefault(key, set()).add(build)
    if not found:
        return None
    key = max(found)
    number, builds = found[key]
    ordered = tuple(sorted(builds))
    prereleases = tuple(sorted(early.get(key, set()) - builds))
    return Release(family, number, ordered[0], ordered, prereleases)


def settle_build(release: Release, seen: str) -> Release | None:
    """The release under the build that ran, or ``None`` when two builds leave it open."""
    if len(release.builds) <= 1:
        return release
    if seen in release.builds:
        return Release(release.family, release.version, seen, release.builds, release.prereleases)
    return None


def per_device_families(devices: object) -> dict[tuple[str, str], set[str]]:
    """``{(family, major): device names}`` for the families that take a result per device."""
    families = devices.get("families") if isinstance(devices, dict) else None
    listed: dict[tuple[str, str], set[str]] = {}
    if not isinstance(families, dict):
        return listed
    for family, majors in families.items():
        if not isinstance(majors, dict):
            continue
        for major, entry in majors.items():
            names = entry.get("devices") if isinstance(entry, dict) else None
            if isinstance(names, list):
                listed[(family, major)] = {n for n in names if isinstance(n, str)}
    return listed


def device_list(
    per_device: dict[tuple[str, str], set[str]], release: Release, targets: list[Target]
) -> set[str] | None:
    """The devices a per-device family lists, after checking every target is one of them."""
    major = release.version.split(".", 1)[0]
    listed = per_device.get((release.family, major))
    if listed is None:
        return None
    for target in targets:
        if target.device not in listed:
            raise ConfigError(
                f"{target.device} is not in src/data/devices.json for {release.family} {major}"
            )
    return listed


# --- the simulator ---------------------------------------------------------------------


def runtime_platform(runtime: dict) -> str:
    platform = runtime.get("platform")
    if isinstance(platform, str) and platform:
        return platform
    match = re.search(r"\.SimRuntime\.([A-Za-z]+)-", str(runtime.get("identifier", "")))
    return match.group(1) if match else ""


def find_runtime(runtimes: list[dict], platform: str, release: Release) -> dict | None:
    """An installed runtime of the released version, preferring a released build.

    A runtime whose build the snapshot lists as a beta or RC of the version never counts,
    so a prerelease is never recorded as the release (ADR 0005).
    """
    matches = []
    for runtime in runtimes:
        number = runtime.get("version")
        if runtime.get("isAvailable") is not True or runtime_platform(runtime) != platform:
            continue
        if not isinstance(number, str) or not VERSION_RE.fullmatch(number):
            continue
        if not IDENTIFIER_RE.fullmatch(str(runtime.get("identifier", ""))):
            continue
        if runtime.get("buildversion") in release.prereleases:
            continue
        if version_key(number) == version_key(release.version):
            matches.append(runtime)
    matches.sort(key=lambda r: r.get("buildversion") not in release.builds)
    return matches[0] if matches else None


def installed_versions(runtimes: list[dict], platform: str) -> str:
    names = sorted(
        {
            f"{r.get('version')} ({r.get('buildversion')})"
            for r in runtimes
            if r.get("isAvailable") is True and runtime_platform(r) == platform
        }
    )
    return ", ".join(names) if names else "none"


def ensure_runtime(
    xcode: Xcode, platform: str, release: Release, download: bool, download_timeout: float
) -> tuple[dict | None, Check]:
    """The runtime for the release, downloaded when missing, and the check that says so."""
    runtimes = xcode.runtimes()
    runtime = find_runtime(runtimes, platform, release)
    note = ""
    if runtime is None and download:
        LOG.info("downloading the %s %s simulator runtime", platform, release.version)
        done = xcode.download_platform(platform, release.version, download_timeout)
        if not done.ok:
            note = f" The download did not finish: {done.said}"
        runtimes = xcode.runtimes()
        runtime = find_runtime(runtimes, platform, release)
    if runtime is None:
        detail = (
            f"No {platform} {release.version} simulator runtime on the runner; installed: "
            f"{installed_versions(runtimes, platform)}.{note}"
        )
        return None, Check(CHECK_RUNTIME, "untested", clean(detail))
    detail = f"{clean(runtime.get('name', platform), 60)}, build {runtime.get('buildversion')}"
    return runtime, Check(CHECK_RUNTIME, "pass", clean(detail))


def pick_device_type(runtime: dict, names: tuple[str, ...]) -> dict | None:
    """The first wanted model the runtime supports, by exact name, case ignored."""
    supported = runtime.get("supportedDeviceTypes")
    if not isinstance(supported, list):
        return None
    by_name = {
        str(t.get("name", "")).casefold(): t
        for t in supported
        if isinstance(t, dict) and IDENTIFIER_RE.fullmatch(str(t.get("identifier", "")))
    }
    for name in names:
        if name.casefold() in by_name:
            return by_name[name.casefold()]
    return None


def new_crash_reports(reports: Path, since: float) -> list[str] | None:
    """Names of crash reports for simulator processes written at or after ``since``.

    A directory that does not exist has no reports. ``None`` when it cannot be read.
    """
    names: list[str] = []
    try:
        candidates = sorted(reports.iterdir())
    except FileNotFoundError:
        return names
    except OSError:
        return None
    for path in candidates:
        if path.suffix not in (".ips", ".crash"):
            continue
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_mtime < since:
                continue
            with path.open("rb") as handle:
                head = handle.read(CRASH_SCAN_BYTES)
        except OSError:
            continue
        if b"CoreSimulator" in head:
            names.append(clean(path.name, 80))
    return names


def not_run(names: tuple[str, ...], reason: str) -> list[Check]:
    return [Check(name, "untested", reason) for name in names]


def boot_check(booted: Completed, timeout: float) -> Check:
    """Only the simulator refusing to boot is a failure; a slow or broken runner is not."""
    if booted.ok:
        return Check(CHECK_BOOT, "pass")
    if booted.code == EXIT_TIMEOUT:
        detail = f"Did not finish booting within {timeout:.0f} seconds on the runner"
        return Check(CHECK_BOOT, "warn", detail)
    if booted.tooling:
        return Check(CHECK_BOOT, "untested", clean(f"The boot could not be run: {booted.said}"))
    return Check(CHECK_BOOT, "fail", clean(f"Did not boot: {booted.said}"))


def stopped(xcode: Xcode, udid: str) -> Check | None:
    """A check that says the simulator stopped by itself, or None while it still runs.

    A simulator that booted and then went down is neither a Settings app that refuses to
    open nor a runtime without one. It is worth a warning under its own name: a small
    runner can lose a simulator, and a broken system can too.
    """
    state = xcode.device_state(udid)
    if not state or state == "Booted":
        return None
    detail = (
        f"The simulator stopped by itself after startup (state {state}); Settings was not opened"
    )
    return Check(CHECK_SETTINGS, "warn", clean(detail))


def settings_check(xcode: Xcode, udid: str, app: str) -> Check:
    found = xcode.simctl("get_app_container", udid, app)
    if not found.ok:
        if found.tooling:
            detail = clean(f"The lookup could not be run: {found.said}")
            return Check(CHECK_SETTINGS, "untested", detail)
        gone = stopped(xcode, udid)
        return gone or Check(CHECK_SETTINGS, "untested", f"{app} is not in this runtime")
    launched = xcode.simctl("launch", udid, app)
    if launched.ok:
        return Check(CHECK_SETTINGS, "pass")
    if launched.tooling:
        detail = clean(f"The launch could not be run: {launched.said}")
        return Check(CHECK_SETTINGS, "untested", detail)
    gone = stopped(xcode, udid)
    return gone or Check(CHECK_SETTINGS, "fail", clean(f"Settings did not open: {launched.said}"))


def screenshot_check(shot: Completed, path: Path) -> Check:
    """A screenshot is evidence to keep. Its absence says nothing about the build."""
    if not shot.ok:
        return Check(CHECK_SCREENSHOT, "untested", clean(f"No screenshot: {shot.said}"))
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            magic = handle.read(len(PNG_MAGIC))
    except OSError as error:
        return Check(CHECK_SCREENSHOT, "untested", clean(f"No screenshot file: {error}"))
    if magic != PNG_MAGIC or size < MIN_SCREENSHOT_BYTES:
        return Check(CHECK_SCREENSHOT, "untested", f"The file is not a PNG image ({size} bytes)")
    return Check(CHECK_SCREENSHOT, "pass")


def crash_check(reports: Path, since: float) -> Check:
    crashed = new_crash_reports(reports, since)
    if crashed is None:
        return Check(CHECK_CRASHES, "untested", "The runner's crash reports could not be read")
    if not crashed:
        return Check(CHECK_CRASHES, "pass")
    shown = ", ".join(crashed[:MAX_CRASH_NAMES])
    more = f" and {len(crashed) - MAX_CRASH_NAMES} more" if len(crashed) > MAX_CRASH_NAMES else ""
    detail = clean(f"{len(crashed)} crash report(s) on the runner: {shown}{more}")
    return Check(CHECK_CRASHES, "warn", detail)


def check_simulator(
    xcode: Xcode,
    platform: str,
    runtime: dict,
    target: Target,
    release: Release,
    screenshot: Path,
    *,
    boot_timeout: float = DEFAULT_BOOT_TIMEOUT,
    settle: float = DEFAULT_SETTLE,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    crash_reports: Path | None = None,
) -> Outcome:
    """Create, boot and exercise one simulator, then delete it. Never raises for a tool error."""
    outcome = Outcome(target)
    checks = outcome.checks
    device_type = pick_device_type(runtime, target.simulator)
    if device_type is None:
        reason = (
            f"The {clean(runtime.get('name', platform), 60)} runtime has no simulator named "
            f"{' or '.join(target.simulator)}"
        )
        checks.append(Check(CHECK_MODEL, "untested", clean(reason)))
        checks.extend(not_run(SIMULATOR_CHECKS[1:], "Not run: no simulator of this model"))
        return outcome
    outcome.simulator = clean(device_type.get("name", ""), 80)

    created = xcode.simctl(
        "create",
        f"orbit-{device_slug(target.device)}",
        str(device_type["identifier"]),
        str(runtime["identifier"]),
    )
    found = UDID_RE.search(created.out)
    udid = found.group(0) if found else ""
    try:
        if not created.ok or not udid:
            reason = f"The simulator could not be created: {created.said}"
            checks.append(Check(CHECK_MODEL, "untested", clean(reason)))
            checks.extend(not_run(SIMULATOR_CHECKS[1:], "Not run: the simulator was not created"))
            return outcome
        checks.append(Check(CHECK_MODEL, "pass", outcome.simulator))

        started = clock()
        booted = boot_check(
            xcode.simctl("bootstatus", udid, "-b", timeout=boot_timeout), boot_timeout
        )
        checks.append(booted)
        if booted.status != "pass":
            checks.extend(not_run(SIMULATOR_CHECKS[2:], "Not run: the simulator did not boot"))
            return outcome

        asked = xcode.simctl(
            "getenv", udid, "SIMULATOR_RUNTIME_BUILD_VERSION", timeout=GETENV_TIMEOUT
        )
        reported = asked.out.strip()
        if BUILD_RE.fullmatch(reported):
            build, source = reported, "reported by the running system"
        else:
            build, source = str(runtime.get("buildversion", "")), "from the runtime's listing"
        if build == release.build:
            checks.append(Check(CHECK_BUILD, "pass", clean(f"Build {build}, {source}")))
        else:
            detail = (
                f"The simulator runtime is build {build or 'unknown'}, {source}; the released "
                f"build is {release.build}. Apple can ship a simulator runtime under its own build."
            )
            checks.append(Check(CHECK_BUILD, "warn", clean(detail)))

        checks.append(settings_check(xcode, udid, SETTINGS_APP[platform]))
        sleep(settle)

        try:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            LOG.warning("the screenshot directory could not be made: %s", clean(error))
        checks.append(
            screenshot_check(xcode.simctl("io", udid, "screenshot", str(screenshot)), screenshot)
        )

        reports = crash_reports or Path.home() / "Library" / "Logs" / "DiagnosticReports"
        checks.append(crash_check(reports, started))
    finally:
        if udid:
            xcode.simctl("shutdown", udid)
            xcode.simctl("delete", udid)
    return outcome


def check_macos(xcode: Xcode, release: Release) -> tuple[Check, str]:
    """Whether the runner itself is on a released macOS build, and the build it is on."""
    number = xcode.call([SW_VERS, "-productVersion"])
    build = xcode.call([SW_VERS, "-buildVersion"])
    if not number.ok or not build.ok:
        reason = f"The runner's macOS build could not be read: {build.said}"
        return Check(CHECK_MAC_RUNNER, "untested", clean(reason)), ""
    seen = build.out.strip()
    have = f"macOS {clean(number.out, 20)} ({clean(seen, 20)})"
    if seen in release.builds:
        return Check(CHECK_MAC_RUNNER, "pass", have), seen
    wanted = " or ".join(release.builds)
    detail = f"The runner image is on {have}; the released build is {wanted}"
    return Check(CHECK_MAC_RUNNER, "untested", clean(detail)), seen


# --- results ---------------------------------------------------------------------------


def device_status(checks: list[Check], proof: str) -> str:
    """One device's status from its own checks.

    ``fail`` when a check failed. ``warn`` when the ``proof`` check passed: the system booted
    in the simulator, or the runner is on the released build. Otherwise ``untested``: an
    installed runtime alone says nothing about a device. Never ``pass``, because the check
    for the physical device is always ``untested``.
    """
    if any(c.status == "fail" for c in checks):
        return "fail"
    if any(c.name == proof and c.status == "pass" for c in checks):
        return "warn"
    return "untested"


def combined(statuses: list[str]) -> str:
    for status in ("fail", "warn"):
        if status in statuses:
            return status
    return "untested"


def runner_name(xcode_version: str, environ: dict[str, str], what: str) -> str:
    run_id = environ.get("GITHUB_RUN_ID", "")
    attempt = environ.get("GITHUB_RUN_ATTEMPT", "")
    repository = REPOSITORY_RE.fullmatch(environ.get("GITHUB_REPOSITORY", ""))
    where = "local run"
    if RUN_ID_RE.fullmatch(run_id) and RUN_ID_RE.fullmatch(attempt) and repository:
        where = f"GitHub Actions {repository.group(1)} run {run_id} attempt {attempt}"
    tool = f"Xcode {xcode_version}" if xcode_version else "Xcode"
    return clean(f"{where} ({tool}, {what})", 200)


def result_document(
    release: Release,
    status: str,
    checks: list[dict[str, str]],
    tested_at: str,
    runner: str,
    device: str = "",
) -> dict[str, object]:
    doc: dict[str, object] = {
        "vendor": VENDOR,
        "family": release.family,
        "build": release.build,
        "version": release.version,
        "stage": "release",
        "status": status,
        "checks": checks,
        "testedAt": tested_at,
        "runner": runner,
    }
    if device:
        doc["device"] = device
    return doc


def write_result(out: Path, doc: dict[str, object]) -> Path:
    base = out / "results" / VENDOR / str(doc["family"])
    device = doc.get("device")
    if device:
        path = base / str(doc["build"]) / f"{device_slug(str(device))}.json"
    else:
        path = base / f"{doc['build']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def summary_markdown(platform: str, docs: list[dict[str, object]], notes: list[str]) -> str:
    def cell(value: object) -> str:
        return clean(value, 400).replace("\\", "\\\\").replace("|", "\\|") or "-"

    lines = [
        f"### Apple validation: {platform}",
        "",
        "Evidence from a GitHub runner only. The physical device is not tested here.",
        "",
    ]
    lines += [f"- {clean(note, 400)}" for note in notes]
    if notes:
        lines.append("")
    if docs:
        lines += [
            "| Family | Version | Build | Device | Result | Check | Status | Detail |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    for doc in docs:
        for check in doc["checks"]:
            row = (
                doc["family"],
                doc["version"],
                doc["build"],
                doc.get("device", ""),
                doc["status"],
                check["name"],
                check["status"],
                check.get("detail", ""),
            )
            lines.append("| " + " | ".join(cell(v) for v in row) + " |")
    return "\n".join(lines) + "\n"


def open_builds(release: Release, seen: str) -> str:
    have = f"the runner has build {seen}" if seen else "the runner has neither"
    return (
        f"{release.family} {release.version} was released as builds "
        f"{' and '.join(release.builds)}; {have}, so no result was written"
    )


def validate_platform(
    platform: str,
    targets: list[Target],
    releases: dict[str, Release],
    per_device: dict[tuple[str, str], set[str]],
    xcode: Xcode,
    out: Path,
    *,
    environ: dict[str, str],
    tested_at: str,
    download: bool = True,
    download_timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    boot_timeout: float = DEFAULT_BOOT_TIMEOUT,
    settle: float = DEFAULT_SETTLE,
    sleep: Callable[[float], None] = time.sleep,
    crash_reports: Path | None = None,
    emit: Callable[[dict[str, object]], None] | None = None,
    note: Callable[[str], None] | None = None,
) -> list[dict[str, object]]:
    """Run every target of one platform and return the result documents, in file order.

    ``emit`` gets each document the moment it is complete, so a job that is cancelled or
    runs out of time keeps what it finished. ``note`` gets a line for a family that was left
    without a result. A family with no entry in ``releases`` is skipped.
    """
    docs: list[dict[str, object]] = []

    def done(doc: dict[str, object]) -> None:
        docs.append(doc)
        if emit:
            emit(doc)

    def left_out(line: str) -> None:
        LOG.warning("%s", line)
        if note:
            note(line)

    plan: list[tuple[Release, list[Target], set[str] | None]] = []
    for family in PLATFORM_FAMILIES[platform]:
        mine = [t for t in targets if t.family == family]
        if mine and family in releases:
            # Refuse a device the per-device list lacks now, before a runtime is downloaded.
            plan.append((releases[family], mine, device_list(per_device, releases[family], mine)))

    xcode_version = xcode.version()
    LOG.info("Xcode %s", xcode_version or "unknown")
    for release, mine, listed in plan:
        family = release.family
        LOG.info("%s %s (%s): %d device(s)", family, release.version, release.build, len(mine))
        if platform == "macOS":
            mac, seen = check_macos(xcode, release)
            settled = settle_build(release, seen)
            if settled is None:
                left_out(open_builds(release, seen))
                continue
            checks = [mac.document()]
            checks += [
                Check(CHECK_MAC_PHYSICAL, "untested", MAC_PHYSICAL_DETAIL).document(f"{t.device}: ")
                for t in mine
            ]
            runner = runner_name(xcode_version, environ, "macOS runner image")
            status = device_status([mac], CHECK_MAC_RUNNER)
            done(result_document(settled, status, checks, tested_at, runner))
            continue

        runtime, runtime_check = ensure_runtime(
            xcode, platform, release, download, download_timeout
        )
        seen = str(runtime.get("buildversion", "")) if runtime else ""
        settled = settle_build(release, seen)
        if settled is None:
            left_out(open_builds(release, seen))
            continue
        shared: list[dict[str, str]] = [runtime_check.document()]
        statuses: list[str] = []
        for target in mine:
            if runtime is None:
                reason = "Not run: no simulator runtime for the version"
                outcome = Outcome(target, not_run(SIMULATOR_CHECKS, reason))
            else:
                LOG.info("%s: %s", family, target.device)
                shot = out / "screenshots" / f"{family}-{device_slug(target.device)}.png"
                outcome = check_simulator(
                    xcode,
                    platform,
                    runtime,
                    target,
                    settled,
                    shot,
                    boot_timeout=boot_timeout,
                    settle=settle,
                    sleep=sleep,
                    crash_reports=crash_reports,
                )
            status = device_status(outcome.checks, CHECK_BOOT)
            outcome.checks.append(Check(CHECK_PHYSICAL, "untested", PHYSICAL_DETAIL))
            if listed is not None:
                checks = [runtime_check.document(), *(c.document() for c in outcome.checks)]
                what = f"{outcome.simulator} simulator" if outcome.simulator else "Simulator"
                runner = runner_name(xcode_version, environ, what)
                done(result_document(settled, status, checks, tested_at, runner, target.device))
            else:
                statuses.append(status)
                shared += [c.document(f"{target.device}: ") for c in outcome.checks]
        if listed is None:
            runner = runner_name(xcode_version, environ, "Simulator")
            done(result_document(settled, combined(statuses), shared, tested_at, runner))
    return docs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORM_FAMILIES))
    parser.add_argument("--out", type=Path, required=True, help="directory to write into")
    parser.add_argument(
        "--version",
        default="",
        help="release version to validate, such as 27.3; empty takes the newest public "
        "release of each family in the snapshot",
    )
    parser.add_argument("--targets", type=Path, default=DEFAULT_TARGETS)
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--devices", type=Path, default=DEFAULT_DEVICES)
    parser.add_argument(
        "--developer-dir",
        default="",
        help="Xcode to use, such as /Applications/Xcode_27.3.app/Contents/Developer; "
        "empty keeps the runner's default",
    )
    parser.add_argument(
        "--no-download",
        action="store_true",
        help="do not ask xcodebuild to download a missing simulator runtime",
    )
    parser.add_argument("--boot-timeout", type=float, default=DEFAULT_BOOT_TIMEOUT)
    parser.add_argument("--download-timeout", type=float, default=DEFAULT_DOWNLOAD_TIMEOUT)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
        stream=sys.stderr,
    )
    logging.Formatter.converter = time.gmtime

    docs: list[dict[str, object]] = []
    notes: list[str] = []

    def write_summary() -> str:
        summary = summary_markdown(args.platform, docs, notes)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "summary.md").write_text(summary, encoding="utf-8")
        return summary

    def emit(doc: dict[str, object]) -> None:
        docs.append(doc)
        LOG.info("%s: %s", doc["status"], write_result(args.out, doc))
        # The whole result on one line, so the run's log holds what the artifact holds.
        LOG.info("result %s", json.dumps(doc, ensure_ascii=True, separators=(",", ":")))
        write_summary()

    try:
        version = args.version.strip()
        if version and not VERSION_RE.fullmatch(version):
            raise ConfigError("--version must be a version number such as 27.3")
        if not 1 <= args.boot_timeout <= 3600 or not 1 <= args.download_timeout <= 7200:
            raise ConfigError("the timeouts are in seconds: boot 1 to 3600, download 1 to 7200")
        xcode = Xcode(developer_dir=args.developer_dir.strip() or None)
        targets = [
            t for t in load_targets(args.targets) if FAMILY_PLATFORM[t.family] == args.platform
        ]
        if not targets:
            raise ConfigError(f"the targets file lists no {args.platform} device")
        snapshot = read_json(args.snapshot, "the releases snapshot")
        releases: dict[str, Release] = {}
        for family in sorted({t.family for t in targets}):
            release = released(snapshot, family, version or None)
            if release is not None:
                releases[family] = release
            elif version and any(released(snapshot, f, version) for f in FAMILY_PLATFORM):
                # A point release that only some families got: nothing to validate here.
                notes.append(f"The snapshot lists no public {family} release {version}; skipped")
                LOG.warning("%s", notes[-1])
            else:
                which = f"version {version}" if version else "any version"
                raise ConfigError(f"the snapshot lists no public Apple release for {which}")
        per_device = per_device_families(read_json(args.devices, "the devices file"))
        validate_platform(
            args.platform,
            targets,
            releases,
            per_device,
            xcode,
            args.out,
            environ=dict(os.environ),
            tested_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            download=not args.no_download,
            download_timeout=args.download_timeout,
            boot_timeout=args.boot_timeout,
            emit=emit,
            note=notes.append,
        )
    except ConfigError as error:
        LOG.error("%s", error)
        return 2

    summary = write_summary()
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if step_summary:
        try:
            with open(step_summary, "a", encoding="utf-8") as handle:
                handle.write(summary)
        except OSError as error:
            LOG.warning("the job summary could not be written: %s", clean(error))
    failed = [doc for doc in docs if doc["status"] == "fail"]
    if failed:
        LOG.error("%d result(s) failed", len(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
