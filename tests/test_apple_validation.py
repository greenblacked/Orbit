"""The Apple validation script: its targets, its release lookup and its result files.

No Xcode and no network: every tool call goes to a fake that answers like ``xcrun simctl``,
``xcodebuild`` and ``sw_vers`` do.
"""

from __future__ import annotations

import json
import os
import re
import time

import pytest
from helpers import REPO, load_script

av = load_script("apple_validation")
check_results = load_script("check_results")

TARGETS_FILE = REPO / "scripts" / "apple_validation_targets.json"
TARGETS = json.loads(TARGETS_FILE.read_text(encoding="utf-8"))
DEVICES = json.loads((REPO / "src" / "data" / "devices.json").read_text(encoding="utf-8"))
DATA = REPO / "src" / "data"

UDID = "0A1B2C3D-0000-4000-8000-00000000ABCD"
PNG = av.PNG_MAGIC + b"\x00" * 4096


def row(family, version, stage, build, vendor="apple"):
    return {"vendor": vendor, "family": family, "version": version, "stage": stage, "build": build}


SNAPSHOT = {
    "releases": [
        row("iOS", "27.3", "release", "24C69"),
        row("iOS", "27.2", "release", "24B91"),
        row("iOS", "27.4", "beta", "24D5033"),
        row("iOS", "27.4", "rc", "24D60"),
        row("iPadOS", "27.3", "release", "24C69"),
        row("watchOS", "27.3", "release", "24S310"),
        row("macOS", "27.3", "release", "26C62"),
        row("iOS", "99.0", "release", "X", vendor="mikrotik"),
    ]
}
ENVIRON = {
    "GITHUB_RUN_ID": "501",
    "GITHUB_RUN_ATTEMPT": "2",
    "GITHUB_REPOSITORY": "someone/orbit",
}


def runtime(version="27.3", build="24C69", platform="iOS", models=("iPhone 16e",)):
    return {
        "identifier": f"com.apple.CoreSimulator.SimRuntime.{platform}-{version.replace('.', '-')}",
        "name": f"{platform} {version}",
        "version": version,
        "buildversion": build,
        "platform": platform,
        "isAvailable": True,
        "supportedDeviceTypes": [
            {
                "name": name,
                "identifier": "com.apple.CoreSimulator.SimDeviceType."
                + re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-"),
            }
            for name in models
        ],
    }


class FakeTools:
    """Answers the tool calls the script makes and remembers them."""

    def __init__(self, runtimes=(), after_download=None, fail=(), on_launch=None):
        self.runtimes = list(runtimes)
        self.after_download = after_download
        self.fail = dict(fail)  # simctl verb -> (code, stderr)
        self.on_launch = on_launch
        self.calls: list[list[str]] = []
        self.envs: list[dict | None] = []
        self.macos = ("27.3", "26C62")
        self.state = "Booted"

    def __call__(self, argv, timeout, env=None):
        self.calls.append(list(argv))
        self.envs.append(env)
        assert timeout > 0
        if argv[0] == av.SW_VERS:
            return av.Completed(0, self.macos[argv[1] == "-buildVersion"] + "\n", "")
        if argv[:2] == [av.XCODEBUILD, "-version"]:
            return av.Completed(0, "Xcode 27.3\nBuild version 24C100\n", "")
        if argv[:2] == [av.XCODEBUILD, "-downloadPlatform"]:
            if self.after_download is None:
                return av.Completed(70, "", "runtime ::error:: is not available")
            self.runtimes = list(self.after_download)
            return av.Completed(0, "done\n", "")
        assert argv[:2] == [av.XCRUN, "simctl"], argv
        verb = argv[2]
        if verb in self.fail:
            code, err = self.fail[verb]
            return av.Completed(code, "", err)
        if verb == "list" and argv[3] == "devices":
            listed = {"com.apple.CoreSimulator.SimRuntime.iOS-27-3": [{"udid": UDID}]}
            listed["com.apple.CoreSimulator.SimRuntime.iOS-27-3"][0]["state"] = self.state
            return av.Completed(0, json.dumps({"devices": listed}), "")
        if verb == "list":
            return av.Completed(0, json.dumps({"runtimes": self.runtimes}), "")
        if verb == "create":
            return av.Completed(0, UDID + "\n", "")
        if verb == "getenv":
            return av.Completed(0, self.runtimes[0]["buildversion"] + "\n", "")
        if verb == "launch" and self.on_launch:
            self.on_launch()
        if verb == "io":
            with open(argv[-1], "wb") as handle:
                handle.write(PNG)
        return av.Completed(0, "", "")

    def verbs(self):
        return [c[2] for c in self.calls if c[:2] == [av.XCRUN, "simctl"]]


def run_platform(tmp_path, platform, tools, targets=None, **options):
    targets = targets or [
        av.Target(t["family"], t["device"], tuple(t.get("simulator", ())))
        for t in TARGETS["targets"]
        if av.FAMILY_PLATFORM[t["family"]] == platform
    ]
    releases = {t.family: av.released(SNAPSHOT, t.family, None) for t in targets}
    crash_reports = tmp_path / "reports"
    crash_reports.mkdir(exist_ok=True)
    docs = av.validate_platform(
        platform,
        targets,
        releases,
        av.per_device_families(DEVICES),
        av.Xcode(run=tools),
        tmp_path / "out",
        environ=ENVIRON,
        tested_at="2026-12-16T10:00:00Z",
        sleep=lambda seconds: None,
        crash_reports=crash_reports,
        **options,
    )
    for doc in docs:
        av.write_result(tmp_path / "out", doc)
    return docs


def statuses(doc):
    return {c["name"]: c["status"] for c in doc["checks"]}


IPHONE = [av.Target("iOS", "iPhone 16e", ("iPhone 16e",))]


# --- the targets file --------------------------------------------------------------------


def test_the_targets_file_is_valid_and_covers_every_platform():
    assert av.validate_targets(TARGETS) == []
    families = {t["family"] for t in TARGETS["targets"]}
    assert families == set(av.FAMILY_PLATFORM)


def test_every_per_device_target_is_a_device_apple_lists_for_the_family():
    listed = av.per_device_families(DEVICES)
    for target in TARGETS["targets"]:
        names = listed.get((target["family"], "27"))
        if names is not None:
            assert target["device"] in names, target


@pytest.mark.parametrize(
    "doc",
    [
        [],
        {"schema": 2, "targets": []},
        {"schema": 1, "targets": []},
        {"schema": 1, "targets": [{"family": "iOS", "device": "iPhone", "simulator": []}]},
        {"schema": 1, "targets": [{"family": "iOS", "device": "iPhone"}]},
        {"schema": 1, "targets": [{"family": "Android", "device": "Px", "simulator": ["Px"]}]},
        {"schema": 1, "targets": [{"family": "iOS", "device": "a\nb", "simulator": ["iPhone"]}]},
        {"schema": 1, "targets": [{"family": "iOS", "device": "iPhone", "simulator": ["$(id)"]}]},
        {"schema": 1, "targets": [{"family": "iOS", "device": "iPhone", "simulator": ["A", "a"]}]},
        {"schema": 1, "targets": [{"family": "macOS", "device": "Mac", "simulator": ["Mac"]}]},
        {"schema": 1, "targets": [{"family": "iOS", "device": "iPhone", "url": "https://x.example"}]},
        {
            "schema": 1,
            "targets": [{"family": "iOS", "device": "iPhone", "simulator": ["iPhone"]}] * 2,
        },
    ],
)  # fmt: skip
def test_a_bad_targets_document_is_refused(doc):
    assert av.validate_targets(doc)


def test_a_targets_list_over_the_cap_is_refused():
    entries = [
        {"family": "iOS", "device": f"iPhone {i}", "simulator": ["iPhone"]}
        for i in range(av.MAX_TARGETS + 1)
    ]
    assert av.validate_targets({"schema": 1, "targets": entries}) == [
        f"targets must have at most {av.MAX_TARGETS} entries"
    ]


# --- which release is validated ------------------------------------------------------------


def test_the_newest_public_release_is_chosen_and_never_a_beta_or_an_rc():
    assert av.released(SNAPSHOT, "iOS", None) == av.Release("iOS", "27.3", "24C69")
    assert av.released(SNAPSHOT, "iOS", "27.2") == av.Release("iOS", "27.2", "24B91")
    assert av.released(SNAPSHOT, "iOS", "27.3.0").build == "24C69"
    assert av.released(SNAPSHOT, "iOS", "27.4") is None
    assert av.released(SNAPSHOT, "tvOS", None) is None
    with pytest.raises(av.ConfigError):
        av.released({"releases": "x"}, "iOS", None)


def test_the_bundled_snapshot_has_a_release_for_every_family_in_the_targets():
    snapshot = json.loads((DATA / "releases.json").read_text(encoding="utf-8"))
    for family in {t["family"] for t in TARGETS["targets"]}:
        release = av.released(snapshot, family, None)
        assert av.BUILD_RE.fullmatch(release.build)


def test_the_slug_is_the_one_check_results_uses():
    for name in ("iPad Pro 12.9-inch (6th generation)", "iPhone 16e", "  Apple TV 4K  "):
        assert av.device_slug(name) == check_results.device_slug(name)


# --- text from a tool ----------------------------------------------------------------------


def test_tool_output_is_one_trimmed_line_with_no_workflow_command():
    text = av.clean("a\x1b[31m\n::error::boom\u202e  ##[group]x" + "y" * 400)
    assert "\n" not in text and "\x1b" not in text and "\u202e" not in text
    assert "::" not in text and "##[" not in text
    assert len(text) <= av.MAX_DETAIL and text.endswith("\u2026")


def test_a_missing_tool_and_a_timeout_are_exit_statuses_not_exceptions():
    missing = av.run_command(["/nonexistent/orbit-no-such-tool"], 5)
    assert missing.code == 127 and "not installed" in missing.err
    slow = av.run_command([os.path.realpath("/bin/sleep"), "5"], 0.2)
    assert slow.code == 124 and "timed out" in slow.err


def test_only_an_xcode_under_applications_can_be_selected():
    tools = FakeTools()
    xcode = av.Xcode(run=tools, developer_dir="/Applications/Xcode_27.3.app/Contents/Developer")
    assert xcode.version() == "27.3 (24C100)"
    assert tools.envs[0]["DEVELOPER_DIR"] == "/Applications/Xcode_27.3.app/Contents/Developer"
    for bad in ("/opt/Xcode.app/Contents/Developer", "/Applications/Xcode.app/../x", "Xcode"):
        with pytest.raises(av.ConfigError):
            av.Xcode(run=tools, developer_dir=bad)


# --- a simulator run -----------------------------------------------------------------------


def test_a_clean_run_is_a_warn_with_the_physical_device_untested(tmp_path):
    tools = FakeTools([runtime()])
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "warn" and doc["device"] == "iPhone 16e"
    assert doc["build"] == "24C69" and doc["version"] == "27.3" and doc["stage"] == "release"
    seen = statuses(doc)
    assert seen.pop(av.CHECK_PHYSICAL) == "untested"
    assert set(seen) == {av.CHECK_RUNTIME, *av.SIMULATOR_CHECKS}
    assert set(seen.values()) == {"pass"}
    assert doc["runner"] == (
        "GitHub Actions orbit run 501 attempt 2 (Xcode 27.3 (24C100), iPhone 16e simulator)"
    )
    assert (tmp_path / "out" / "screenshots" / "iOS-iphone-16e.png").read_bytes() == PNG
    # The simulator is always shut down and deleted, and nothing was downloaded.
    assert tools.verbs()[-2:] == ["shutdown", "delete"]
    assert not any("-downloadPlatform" in call for call in tools.calls)


def test_every_argument_is_passed_as_one_argv_item_with_absolute_tools(tmp_path):
    tools = FakeTools([runtime()])
    run_platform(tmp_path, "iOS", tools, IPHONE)
    for call in tools.calls:
        assert call[0] in (av.XCRUN, av.XCODEBUILD, av.SW_VERS)
        assert all(isinstance(item, str) and item for item in call)
    create = next(c for c in tools.calls if c[2:3] == ["create"])
    assert create[3:] == [
        "orbit-iphone-16e",
        "com.apple.CoreSimulator.SimDeviceType.iPhone-16e",
        "com.apple.CoreSimulator.SimRuntime.iOS-27-3",
    ]


def test_the_written_files_pass_the_repository_result_check(tmp_path):
    models = [n for t in TARGETS["targets"] for n in t.get("simulator", ())]
    run_platform(tmp_path, "iOS", FakeTools([runtime(models=models)]))
    watch = runtime(build="24S310", platform="watchOS", models=models)
    run_platform(tmp_path, "watchOS", FakeTools([watch]))
    run_platform(tmp_path, "macOS", FakeTools())
    results = tmp_path / "out" / "results"
    found = check_results.problems(
        results, DATA / "releases.json", DATA / "families.json", DATA / "devices.json"
    )
    assert found == []
    names = sorted(str(p.relative_to(results)) for p in results.rglob("*.json"))
    assert names == [
        "apple/iOS/24C69/iphone-14-pro-max.json",
        "apple/iOS/24C69/iphone-15-pro-max.json",
        "apple/iOS/24C69/iphone-16e.json",
        "apple/iPadOS/24C69/ipad-9th-generation.json",
        "apple/iPadOS/24C69/ipad-mini-a17-pro.json",
        "apple/iPadOS/24C69/ipad-pro-12-9-inch-6th-generation.json",
        "apple/macOS/26C62.json",
        "apple/watchOS/24S310.json",
    ]


def test_a_family_without_a_device_list_gets_one_file_with_the_device_in_each_check(tmp_path):
    watch = runtime(build="24S310", platform="watchOS", models=["Apple Watch Ultra 2 (49mm)"])
    (doc,) = run_platform(tmp_path, "watchOS", FakeTools([watch]))
    assert "device" not in doc and doc["status"] == "warn"
    names = [c["name"] for c in doc["checks"]]
    assert names[0] == av.CHECK_RUNTIME
    assert all(n.startswith("Apple Watch Ultra 2: ") for n in names[1:])


def test_each_simulator_platform_opens_its_own_settings_app(tmp_path):
    assert set(av.SETTINGS_APP) == set(av.PLATFORM_FAMILIES) - {"macOS"}
    watch = runtime(build="24S310", platform="watchOS", models=["Apple Watch Ultra 2 (49mm)"])
    tools = FakeTools([watch])
    run_platform(tmp_path, "watchOS", tools)
    launch = next(c for c in tools.calls if c[2:3] == ["launch"])
    assert launch[3:] == [UDID, "com.apple.NanoSettings"]


def test_a_missing_runtime_is_downloaded_for_the_released_version(tmp_path):
    tools = FakeTools([runtime("27.0", "24A335")], after_download=[runtime()])
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "warn"
    download = next(c for c in tools.calls if "-downloadPlatform" in c)
    assert download == [av.XCODEBUILD, "-downloadPlatform", "iOS", "-buildVersion", "27.3"]


def test_no_runtime_means_untested_with_the_reason_and_no_simulator(tmp_path):
    tools = FakeTools([runtime("27.0", "24A335")])
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "untested"
    assert set(statuses(doc).values()) == {"untested"}
    detail = doc["checks"][0]["detail"]
    assert "No iOS 27.3 simulator runtime" in detail and "27.0 (24A335)" in detail
    assert "The download did not finish" in detail and "::" not in detail
    assert "create" not in tools.verbs()


def test_no_download_is_attempted_when_it_is_switched_off(tmp_path):
    tools = FakeTools([runtime("27.0", "24A335")], after_download=[runtime()])
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE, download=False)
    assert doc["status"] == "untested"
    assert not any("-downloadPlatform" in call for call in tools.calls)


def test_a_runtime_of_another_platform_or_an_unavailable_one_does_not_count():
    release = av.Release("iOS", "27.3", "24C69")
    gone = {**runtime(), "isAvailable": False}
    assert av.find_runtime([runtime(platform="tvOS"), gone], "iOS", release) is None
    other, exact = runtime(build="24C68"), runtime()
    assert av.find_runtime([other, exact], "iOS", release) is exact
    legacy = {k: v for k, v in runtime("27.3.0").items() if k != "platform"}
    legacy["identifier"] = "com.apple.CoreSimulator.SimRuntime.iOS-27-3"
    assert av.find_runtime([legacy], "iOS", release) is legacy


def test_a_beta_or_rc_of_the_version_is_listed_as_a_prerelease():
    snapshot = {
        "releases": [
            row("iOS", "27.3", "beta", "24C5058a"),
            row("iOS", "27.3", "rc", "24C65"),
            row("iOS", "27.3", "release", "24C69"),
            row("iOS", "27.4", "rc", "24D60"),
        ]
    }
    release = av.released(snapshot, "iOS", None)
    assert release.build == "24C69"
    assert release.prereleases == ("24C5058a", "24C65")
    assert av.settle_build(release, "24C69").prereleases == release.prereleases
    two = {"releases": [*snapshot["releases"], row("iOS", "27.3", "release", "24C70")]}
    both = av.released(two, "iOS", None)
    assert av.settle_build(both, "24C70").prereleases == ("24C5058a", "24C65")


def test_a_prerelease_runtime_is_never_run_as_the_release():
    release = av.Release("iOS", "27.3", "24C69", prereleases=("24C5058a", "24C65"))
    rc, beta = runtime(build="24C65"), runtime(build="24C5058a")
    assert av.find_runtime([rc, beta], "iOS", release) is None
    own = runtime(build="24C64")
    assert av.find_runtime([rc, own], "iOS", release) is own


def test_only_a_prerelease_runtime_on_the_runner_is_untested(tmp_path):
    snapshot = {
        "releases": [
            row("iOS", "27.3", "rc", "24C65"),
            row("iOS", "27.3", "release", "24C69"),
        ]
    }
    release = av.released(snapshot, "iOS", None)
    tools = FakeTools([runtime(build="24C65")], after_download=[runtime(build="24C65")])
    runtime_found, check = av.ensure_runtime(av.Xcode(run=tools), "iOS", release, True, 60)
    assert runtime_found is None
    assert check.status == "untested"
    assert "24C65" in check.detail


def test_a_model_the_runtime_does_not_have_is_untested_not_failed(tmp_path):
    tools = FakeTools([runtime(models=["iPhone 18 Pro"])])
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "untested"  # an installed runtime says nothing about this device
    seen = statuses(doc)
    assert seen[av.CHECK_RUNTIME] == "pass"
    assert {seen[name] for name in av.SIMULATOR_CHECKS} == {"untested"}
    assert "has no simulator named iPhone 16e" in doc["checks"][1]["detail"]
    assert "create" not in tools.verbs()


def test_the_first_model_name_the_runtime_supports_is_used(tmp_path):
    names = ("Apple TV 4K (2nd generation)", "apple tv 4k (3rd generation)")
    target = av.Target("tvOS", "Apple TV 4K", names)
    tv = runtime(build="24K312", platform="tvOS", models=["Apple TV 4K (3rd generation)"])
    snapshot = {"releases": [row("tvOS", "27.3", "release", "24K312")]}
    docs = av.validate_platform(
        "tvOS",
        [target],
        {"tvOS": av.released(snapshot, "tvOS", None)},
        {},
        av.Xcode(run=FakeTools([tv])),
        tmp_path,
        environ={},
        tested_at="2026-12-16T10:00:00Z",
        sleep=lambda seconds: None,
        crash_reports=tmp_path,
    )
    assert docs[0]["checks"][1]["detail"] == "Apple TV 4K (3rd generation)"
    assert docs[0]["runner"] == "local run (Xcode 27.3 (24C100), Simulator)"


def test_a_simulator_that_refuses_to_boot_fails_and_is_still_deleted(tmp_path):
    tools = FakeTools([runtime()], fail={"bootstatus": (149, "Unable to boot device")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "fail"
    seen = statuses(doc)
    assert seen[av.CHECK_BOOT] == "fail" and seen[av.CHECK_SETTINGS] == "untested"
    assert tools.verbs()[-2:] == ["shutdown", "delete"]


@pytest.mark.parametrize(("code", "status"), [(124, "warn"), (126, "untested"), (127, "untested")])
def test_a_boot_that_times_out_or_cannot_run_is_the_runners_trouble_not_a_failure(
    tmp_path, code, status
):
    tools = FakeTools([runtime()], fail={"bootstatus": (code, "timed out after 600 seconds")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert statuses(doc)[av.CHECK_BOOT] == status
    assert doc["status"] == "untested"  # it never booted, so nothing about the device is known
    assert "launch" not in tools.verbs() and tools.verbs()[-2:] == ["shutdown", "delete"]


def test_settings_that_does_not_open_fails(tmp_path):
    tools = FakeTools([runtime()], fail={"launch": (1, "FBSOpenApplicationErrorDomain")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "fail" and statuses(doc)[av.CHECK_SETTINGS] == "fail"


def test_a_launch_that_times_out_is_untested_not_failed(tmp_path):
    tools = FakeTools([runtime()], fail={"launch": (124, "timed out after 120 seconds")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "warn" and statuses(doc)[av.CHECK_SETTINGS] == "untested"


def test_a_screenshot_that_cannot_be_taken_is_untested_not_failed(tmp_path):
    tools = FakeTools([runtime()], fail={"io": (1, "no display")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "warn" and statuses(doc)[av.CHECK_SCREENSHOT] == "untested"


@pytest.mark.parametrize("verb", ["get_app_container", "launch"])
def test_a_simulator_that_stops_by_itself_after_startup_is_a_warning_under_its_own_name(
    tmp_path, verb
):
    tools = FakeTools(
        [runtime()], fail={verb: (149, "Unable to lookup in current state: Shutdown")}
    )
    tools.state = "Shutdown"
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    settings = next(c for c in doc["checks"] if c["name"] == av.CHECK_SETTINGS)
    assert settings["status"] == "warn" and doc["status"] == "warn"
    assert settings["detail"] == (
        "The simulator stopped by itself after startup (state Shutdown); Settings was not opened"
    )


def test_a_settings_app_missing_from_the_runtime_is_untested(tmp_path):
    tools = FakeTools([runtime()], fail={"get_app_container": (2, "No such file")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert doc["status"] == "warn" and statuses(doc)[av.CHECK_SETTINGS] == "untested"
    assert "launch" not in tools.verbs()


def test_a_simulator_that_cannot_be_created_is_untested(tmp_path):
    tools = FakeTools([runtime()], fail={"create": (1, "Invalid device type")})
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    assert statuses(doc)[av.CHECK_MODEL] == "untested" and doc["status"] == "untested"
    assert "bootstatus" not in tools.verbs() and "delete" not in tools.verbs()


def test_a_runtime_under_another_build_is_a_warning_that_names_both(tmp_path):
    tools = FakeTools([runtime(build="24C68")])
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    build = next(c for c in doc["checks"] if c["name"] == av.CHECK_BUILD)
    assert build["status"] == "warn" and "24C68" in build["detail"] and "24C69" in build["detail"]
    assert doc["build"] == "24C69"


def test_only_a_real_png_counts_as_a_screenshot(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"<html>" * 400)
    assert av.screenshot_check(av.Completed(0, "", ""), shot).status == "untested"
    assert av.screenshot_check(av.Completed(0, "", ""), tmp_path / "none.png").status == "untested"
    assert av.screenshot_check(av.Completed(1, "", "no display"), shot).status == "untested"
    shot.write_bytes(PNG)
    assert av.screenshot_check(av.Completed(0, "", ""), shot).status == "pass"


def test_only_new_simulator_crash_reports_are_counted(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "old.ips").write_bytes(b"CoreSimulator")
    os.utime(reports / "old.ips", (1000, 1000))
    (reports / "Preferences-2026.ips").write_bytes(b'{"procPath":"/Library/CoreSimulator/x"}')
    (reports / "Finder.ips").write_bytes(b'{"procPath":"/System/Finder"}')
    (reports / "notes.txt").write_bytes(b"CoreSimulator")
    assert av.new_crash_reports(reports, 2000) == ["Preferences-2026.ips"]
    assert av.new_crash_reports(tmp_path / "missing", 0) == []
    # A place that cannot be listed is not the same as no crash.
    assert av.new_crash_reports(reports / "notes.txt", 0) is None
    assert av.crash_check(reports / "notes.txt", 0).status == "untested"


def test_a_crash_report_written_during_the_run_is_a_warning(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()

    def crash():
        (reports / "Preferences-1.ips").write_bytes(b'{"procPath":"/Library/CoreSimulator/x"}')
        future = time.time() + 60
        os.utime(reports / "Preferences-1.ips", (future, future))

    tools = FakeTools([runtime()], on_launch=crash)
    (doc,) = run_platform(tmp_path, "iOS", tools, IPHONE)
    crashes = next(c for c in doc["checks"] if c["name"] == av.CHECK_CRASHES)
    assert crashes["status"] == "warn" and "Preferences-1.ips" in crashes["detail"]
    assert doc["status"] == "warn"


# --- a version released under two builds ---------------------------------------------------

TWO_BUILDS = {
    "releases": [
        row("iOS", "27.2.1", "release", "24B91034"),
        row("iOS", "27.2.1", "release", "24B156"),
        row("iPadOS", "27.2.1", "release", "24B156"),
        row("macOS", "26.6.2", "release", "25G83"),
        row("macOS", "26.6.2", "release", "25G82"),
    ]
}


def run_two_builds(tmp_path, tools, family="iOS", platform="iOS", targets=None):
    release = av.released(TWO_BUILDS, family, None)
    assert len(release.builds) == 2
    notes = []
    docs = av.validate_platform(
        platform,
        targets or IPHONE,
        {family: release},
        {},
        av.Xcode(run=tools),
        tmp_path,
        environ={},
        tested_at="2026-12-16T10:00:00Z",
        sleep=lambda seconds: None,
        crash_reports=tmp_path / "none",
        note=notes.append,
    )
    return docs, notes


def test_the_build_that_ran_decides_between_two_released_builds(tmp_path):
    for build in ("24B156", "24B91034"):
        docs, notes = run_two_builds(tmp_path, FakeTools([runtime("27.2.1", build)]))
        assert [d["build"] for d in docs] == [build] and notes == []
        assert docs[0]["status"] == "warn"
        assert statuses(docs[0])[f"iPhone 16e: {av.CHECK_BUILD}"] == "pass"


def test_two_released_builds_and_neither_on_the_runner_writes_no_result(tmp_path):
    tools = FakeTools([runtime("27.0", "24A335")])
    docs, notes = run_two_builds(tmp_path, tools)
    assert docs == []
    assert notes == [
        "iOS 27.2.1 was released as builds 24B156 and 24B91034; the runner has neither, "
        "so no result was written"
    ]
    assert "create" not in tools.verbs()
    other = FakeTools([runtime("27.2.1", "24B150")])
    docs, notes = run_two_builds(tmp_path, other)
    assert docs == [] and "the runner has build 24B150" in notes[0]
    assert "create" not in other.verbs()


def test_macos_with_two_released_builds_is_filed_under_the_runners_or_left_out(tmp_path):
    macs = [av.Target("macOS", "MacBook Air (M1)", ())]
    tools = FakeTools()
    tools.macos = ("26.6.2", "25G83")
    docs, notes = run_two_builds(tmp_path, tools, "macOS", "macOS", macs)
    assert [d["build"] for d in docs] == ["25G83"] and docs[0]["status"] == "warn"
    tools.macos = ("27.0.1", "26A434")
    docs, notes = run_two_builds(tmp_path, tools, "macOS", "macOS", macs)
    assert docs == [] and "the runner has build 26A434" in notes[0]


# --- order and partial runs ----------------------------------------------------------------


def test_a_device_apple_does_not_list_is_refused_before_any_tool_runs(tmp_path):
    tools = FakeTools([runtime()])
    targets = [*IPHONE, av.Target("iOS", "iPhone 3G", ("iPhone 3G",))]
    with pytest.raises(av.ConfigError, match="iPhone 3G is not in src/data/devices.json"):
        run_platform(tmp_path, "iOS", tools, targets)
    assert tools.calls == []


def test_each_result_is_handed_over_as_soon_as_its_device_is_done(tmp_path):
    seen = []
    tools = FakeTools([runtime(models=["iPhone 16e", "iPhone 15 Pro Max"])])

    def emit(doc):
        seen.append((doc["device"], tools.verbs().count("delete")))

    targets = [*IPHONE, av.Target("iOS", "iPhone 15 Pro Max", ("iPhone 15 Pro Max",))]
    run_platform(tmp_path, "iOS", tools, targets, emit=emit)
    assert seen == [("iPhone 16e", 1), ("iPhone 15 Pro Max", 2)]


# --- macOS ---------------------------------------------------------------------------------


def test_macos_is_untested_while_the_runner_image_is_on_another_build(tmp_path):
    tools = FakeTools()
    tools.macos = ("27.0.1", "26A434")
    (doc,) = run_platform(tmp_path, "macOS", tools)
    assert doc["status"] == "untested" and "device" not in doc
    assert "macOS 27.0.1 (26A434)" in doc["checks"][0]["detail"]
    assert "26C62" in doc["checks"][0]["detail"]
    assert [c["name"] for c in doc["checks"][1:]] == [
        f"MacBook Air (M1): {av.CHECK_MAC_PHYSICAL}",
        f"MacBook Pro (M4 Pro): {av.CHECK_MAC_PHYSICAL}",
    ]
    assert not tools.verbs()


def test_macos_on_the_released_build_is_a_warn_with_each_mac_untested(tmp_path):
    (doc,) = run_platform(tmp_path, "macOS", FakeTools())
    assert doc["status"] == "warn" and doc["build"] == "26C62"
    assert [c["status"] for c in doc["checks"]] == ["pass", "untested", "untested"]


# --- the command line ----------------------------------------------------------------------


def test_a_bad_version_or_xcode_path_exits_2_before_any_tool_runs(tmp_path, monkeypatch):
    def refuse(argv, timeout, env=None):
        raise AssertionError(argv)

    monkeypatch.setattr(av, "run_command", refuse)
    out = str(tmp_path / "out")
    assert av.main(["--platform", "iOS", "--out", out, "--version", "27.3; rm -rf /"]) == 2
    assert av.main(["--platform", "iOS", "--out", out, "--version", "27.9"]) == 2
    assert av.main(["--platform", "iOS", "--out", out, "--developer-dir", "/opt/x"]) == 2
    assert av.main(["--platform", "iOS", "--out", out, "--boot-timeout", "0"]) == 2
    assert not (tmp_path / "out").exists()


def test_a_version_only_other_families_got_is_skipped_with_a_note(tmp_path, monkeypatch):
    snapshot = tmp_path / "releases.json"
    snapshot.write_text(json.dumps(TWO_BUILDS), "utf-8")
    tools = FakeTools()
    monkeypatch.setattr(av, "run_command", tools)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    out = tmp_path / "out"
    args = ["--out", str(out), "--snapshot", str(snapshot), "--version", "27.2.1"]
    assert av.main(["--platform", "watchOS", *args]) == 0
    text = (out / "summary.md").read_text("utf-8")
    assert "- The snapshot lists no public watchOS release 27.2.1; skipped" in text
    assert not (out / "results").exists() and "| Family |" not in text
    assert not tools.verbs()


def test_main_writes_the_results_and_the_summary_and_exits_1_on_a_failure(
    tmp_path, monkeypatch, caplog
):
    caplog.set_level("INFO", logger="apple_validation")
    summary = tmp_path / "step-summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    for name, value in ENVIRON.items():
        monkeypatch.setenv(name, value)
    # A fixed snapshot, so a refresh of the bundled data cannot change the expected build.
    snapshot = tmp_path / "releases.json"
    snapshot.write_text(json.dumps(SNAPSHOT), "utf-8")
    tools = FakeTools()
    tools.macos = ("27.0.1", "26A434")
    monkeypatch.setattr(av, "run_command", tools)
    out = tmp_path / "out"
    args = ["--out", str(out), "--snapshot", str(snapshot)]
    assert av.main(["--platform", "macOS", *args, "--version", ""]) == 0
    doc = json.loads((out / "results" / "apple" / "macOS" / "26C62.json").read_text("utf-8"))
    assert doc["status"] == "untested" and "macOS 27.0.1 (26A434)" in doc["checks"][0]["detail"]
    assert doc["runner"].startswith("GitHub Actions orbit run 501 attempt 2 (")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", doc["testedAt"])
    text = summary.read_text("utf-8")
    assert text == (out / "summary.md").read_text("utf-8")
    assert "| macOS | 27.3 | 26C62 |" in text and "MacBook Air (M1)" in text
    # The log carries the same result, whole and on one line.
    logged = [r.getMessage() for r in caplog.records if r.getMessage().startswith("result ")]
    assert [json.loads(line.removeprefix("result ")) for line in logged] == [doc]
    assert "\n" not in logged[0]

    failing = FakeTools([runtime()], fail={"bootstatus": (1, "a | pipe")})
    monkeypatch.setattr(av, "run_command", failing)
    targets = tmp_path / "targets.json"
    targets.write_text(json.dumps({"schema": 1, "targets": [TARGETS["targets"][0]]}), "utf-8")
    code = av.main(["--platform", "iOS", *args, "--targets", str(targets)])
    assert code == 1
    assert "a \\| pipe" in (out / "summary.md").read_text("utf-8")


# --- the workflow --------------------------------------------------------------------------


def test_the_workflow_is_read_only_pinned_like_ci_and_passes_inputs_through_env():
    text = (REPO / ".github" / "workflows" / "apple-validation.yml").read_text(encoding="utf-8")
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"^permissions: \{\}$", text, flags=re.MULTILINE)
    assert "contents: read" in text and "timeout-minutes: 120" in text
    assert "cancel-in-progress: true" in text and "fail-fast: false" in text
    assert "github.event.pull_request.head.repo.full_name == github.repository" in text
    assert "secrets." not in text and "write" not in text
    assert "python -I scripts/apple_validation.py" in text
    used = re.findall(r"uses: (actions/[a-z-]+@[0-9a-f]{40}  # v[0-9.]+)", text)
    assert len(used) == len(re.findall(r"uses:", text)) == 3
    for action in used:
        assert action in ci, action
    assert text.count("persist-credentials: false") == 1
    for path in ("scripts/apple_validation.py", "scripts/apple_validation_targets.json"):
        assert f"- {path}" in text
    assert "- .github/workflows/apple-validation.yml" in text
    # An input reaches the script only as a quoted environment variable.
    run = text.split("run: >-", 1)[1].split("- name:", 1)[0]
    assert "${{" not in run
    for name in ("ORBIT_PLATFORM", "ORBIT_VERSION", "ORBIT_DEVELOPER_DIR"):
        assert f'"${name}"' in run and re.search(rf"^      {name}: \$\{{\{{ ", text, flags=re.M)
    platforms = re.search(r"platform: \[([A-Za-z, ]+)\]", text).group(1).split(", ")
    assert sorted(platforms) == sorted(av.PLATFORM_FAMILIES)
