# Apple validation

An Apple update should be checked before it is installed on a device, and the check should
run in CI, not by hand. The **Apple validation** workflow runs the checks that a GitHub macOS
runner can run: it boots each device model in Xcode's Simulator on the released version.

## What it checks

`scripts/apple_validation.py` reads `scripts/apple_validation_targets.json`, a list of
`{family, device, simulator}`: the Orbit family, the device's name as `src/data/devices.json`
and the result files spell it, and the Simulator model names to try, first match wins. It
takes the version and the build of each family from the releases snapshot
(`src/data/releases.json`): the version given, or the newest public release. Only a row
with stage `release` counts, so a beta or a release candidate cannot be validated into a
result ([ADR 0005](adr/0005-public-results-only-for-released-builds.md)).

The workflow runs one job per platform. The iOS job covers iPhone and iPad, since both run
in the iOS Simulator runtime.

| Check | Passes when | Otherwise |
| --- | --- | --- |
| Simulator runtime for the released version is installed on the GitHub runner | A runtime of that version is installed, or `xcodebuild -downloadPlatform` installs it within 40 minutes | `untested`, with the versions that are installed and why the download did not finish |
| Simulator of this model is created on the runtime | The runtime supports one of the model names and `simctl create` works | `untested` |
| System boots and finishes startup | `simctl bootstatus -b` returns | `fail` when the simulator refuses to boot; `warn` when it is still booting after 10 minutes, which a slow runner can cause |
| Running system reports the released build | The simulator reports the build in the snapshot | `warn`, naming both builds: Apple can ship a simulator runtime under its own build |
| Settings opens | `simctl launch` starts the platform's Settings app | `fail` when the launch is refused; `warn` when the simulator stopped by itself after startup; `untested` when the runtime has no such app or the tool did not run |
| Screenshot of the running system is captured | `simctl io screenshot` writes a PNG | `untested`: a missing picture says nothing about the system |
| No simulator crash reports during the run | No new crash report of a simulator process appears on the runner | `warn`, with the report names; `untested` when the reports cannot be read |
| Physical device | Never | Always `untested` |

A tool that is missing or runs out of time is the runner's trouble, not the update's, so it
is recorded as `untested` or `warn`, never as `fail`.

macOS has no simulator. Its job compares the runner's own macOS build with the released
build: `pass` when they are equal, `untested` while the runner image is on another build.
Each Mac in the list gets its own physical check, always `untested`.

## What it cannot check

A simulator is not the device, and a hosted runner has no device attached. Installing the
update, Face ID and Touch ID, cellular, Wi-Fi, Bluetooth, Apple Pay, an iCloud account,
signed-in apps, the battery and heat are not exercised. Every result says so in a check that
is always `untested`, and the result's own status is never `pass`:

- `fail`: the simulator refused to boot, or Settings refused to open.
- `warn`: the system booted and nothing failed. This is the best a simulator run gets.
- `untested`: the system never ran, for example no runtime for the version or no simulator
  of the model. An installed runtime alone says nothing about a device.

The same convention as the RouterOS results, where the virtual router passes and the physical
one is `untested`.

Three cases end without a full result:

- Apple publishes simulator runtimes with an Xcode release, not with every update. A point
  release often has none, and then every device is `untested` until Xcode carries it.
- Some versions were released under two builds, one for the newest devices. The result is
  filed under the build the runner ran. When the runner has neither build, no result is
  written and the summary says so.
- A family the given version was not released for is skipped with a line in the summary.

## Running it

**Actions > Apple validation > Run workflow** on the default branch. Both inputs are
optional:

- `version`: the release version, such as `27.3`. Empty takes the newest public release of
  each family in the snapshot.
- `developer_dir`: the Xcode to use, such as
  `/Applications/Xcode_27.3.app/Contents/Developer`, when the runner's default Xcode cannot
  run the runtime. Only a path of that shape is accepted.

It also runs on a pull request that changes the script, the targets file or the workflow,
from this repository only. It is not a required check.

A job fails when a result is `fail`. Each job keeps an `apple-validation-<platform>` artifact
for 14 days with `results/` (in the layout and format of [results/README.md](../results/README.md)),
`screenshots/` and `summary.md`, and writes the same summary on the run's page. The job's
log has each result on one line that starts with `result`, the same JSON as the file.

## Recording a result

The workflow commits nothing and holds no secret or token; the job can read the repository
and nothing else. Each result is saved as soon as its device is done, so a job that is
cancelled keeps what it finished.

To record a run, take the files from the artifact's `results/` and open a pull request into
`dev`. A result file may already exist at the same path, with checks a person ran on the
device itself. A simulator run does not replace those: keep the checks that are already
there and add the simulator checks beside them. The file's status follows the simulator run
until the device itself has been checked. `scripts/check_results.py` checks the files in CI
like any other result ([results/README.md](../results/README.md) has the format).

## Changing the devices

Edit `scripts/apple_validation_targets.json`: at most 40 entries, a plain device name, 1 to 5
Simulator model names for a device (none for a Mac). For iOS and iPadOS the device must be
in `src/data/devices.json`, because those results are stored per device.
`tests/test_apple_validation.py` checks the file.

Locally, on a Mac with Xcode:

```bash
python -I scripts/apple_validation.py --platform iOS --version 27.3 --out out
```

Without Xcode the same command writes every check as `untested` and exits 0.
