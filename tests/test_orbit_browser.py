"""The Release Orbit dial, the time machine and the effects, driven in a real browser.

The clock is fixed (``Date.now`` is 2026-10-12 12:00 UTC) so the window of the dial and the
day the hand points at are the same on every run; the data is the repository's snapshot, which
the test server answers as ``/api/releases.json``. Like the other browser tests, these need the
``playwright`` package and a browser, and are skipped without them unless ``REQUIRE_BROWSER=1``.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

import pytest
from helpers import SITE_DATA

pytestmark = pytest.mark.browser

try:
    import playwright.sync_api  # noqa: F401
except ImportError:
    if os.environ.get("REQUIRE_BROWSER") == "1":
        raise
    pytest.skip(
        "playwright is not installed; CI's site-browser job runs these",
        allow_module_level=True,
    )

SNAPSHOT = json.loads((SITE_DATA / "releases.json").read_text(encoding="utf-8"))
FAMILIES = [
    "iOS",
    "iPadOS",
    "macOS",
    "watchOS",
    "tvOS",
    "visionOS",
    "RouterOS",
    "Android",
    "Windows",
    "SteamOS",
]
NOW = datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc)  # noqa: UP017
CLOCK = "(() => { const t = Date.parse('2026-10-12T12:00:00Z'); Date.now = () => t; })();"
RECORD = """
window.__csp = [];
document.addEventListener("securitypolicyviolation", (e) => {
  window.__csp.push(e.violatedDirective + " " + e.blockedURI);
});
"""
# A browser that reports plenty of cores but has no WebGL.
NO_WEBGL = """
const real = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
  if (/webgl/.test(kind)) {
    window.__webglProbed = true;
    return null;
  }
  return real.call(this, kind, ...rest);
};
Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
"""
MANY_CORES = "Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });"
HAND = "#orbit-dial .hand"
IOS = "#latest-grid [data-family='iOS']"


def make_context(browser, base_url, width=1280, motion="reduce", scripts=(), **options):
    context = browser.new_context(
        viewport={"width": width, "height": 900}, reduced_motion=motion, **options
    )
    for script in (RECORD, CLOCK, *scripts):
        context.add_init_script(script)
    # The web fonts are an outside request: answer them empty so nothing waits or logs.
    context.route(
        re.compile("^(?!" + re.escape(base_url) + "/)"), lambda route: route.fulfill(body="")
    )
    return context


@pytest.fixture
def context(browser, base_url):
    made = make_context(browser, base_url)
    yield made
    made.close()


@pytest.fixture
def page(context):
    return context.new_page()


def when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def in_window(weeks: int, data=SNAPSHOT) -> int:
    start = NOW - timedelta(weeks=weeks)
    return sum(
        1 for r in data["releases"] if r["family"] in FAMILIES and start <= when(r["date"]) <= NOW
    )


def open_front_page(page, base_url):
    page.goto(base_url + "/")
    page.wait_for_selector("#orbit-dial .notch")
    page.wait_for_selector(f"{IOS} .sigil svg")


def serve(page, data):
    page.route(
        "**/api/releases.json",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(data)
        ),
    )


def show_stage(page):
    page.evaluate(
        "() => document.getElementById('orbit-stage')"
        ".scrollIntoView({ block: 'center', behavior: 'instant' })"
    )


def pending(page):
    page.wait_for_function("() => /as of/i.test(document.getElementById('orbit-live').textContent)")


def text(page, selector):
    return page.text_content(selector).strip()


# --- the dial ---------------------------------------------------------------------------


# Each case is a moment either side of midnight UTC where UTC and the browser's zone name
# different days: 22:30 UTC is 00:30 in Kyiv, and 01:30 UTC is 21:30 the day before in New York.
NEAR_MIDNIGHT = [
    ("Europe/Kyiv", "2026-11-25T22:30:00Z"),
    ("America/New_York", "2026-11-26T01:30:00Z"),
]


def count_releases():
    base = next(r for r in SNAPSHOT["releases"] if r["family"] == "iOS")
    data = dict(SNAPSHOT)
    data["releases"] = [
        dict(base, id=f"count-{i}", date=day)
        for i, day in enumerate(
            (
                "2026-11-26T01:20:00Z",
                "2026-11-25T22:20:00Z",
                "2026-11-25T21:59:00Z",
                "2026-11-24T23:30:00Z",
                "2026-11-15T12:00:00Z",
                "2026-11-05T12:00:00Z",
                "2026-10-10T12:00:00Z",
            )
        )
    ]
    return data


def at_moment(browser, base_url, zone, moment, **options):
    clock = f"(() => {{ const t = Date.parse('{moment}'); Date.now = () => t; }})();"
    context = make_context(browser, base_url, timezone_id=zone, scripts=[clock], **options)
    page = context.new_page()
    serve(page, count_releases())
    page.goto(base_url + "/")
    page.wait_for_selector("#orbit-dial .notch")
    return context, page


def as_date(label: str) -> datetime:
    return datetime.strptime(re.sub(r"^(Now, |As of )", "", label), "%b %d, %Y")


@pytest.mark.parametrize(("zone", "moment"), NEAR_MIDNIGHT)
def test_stepping_back_from_now_lands_on_the_day_before(browser, base_url, zone, moment):
    context, page = at_moment(browser, base_url, zone, moment)
    try:
        page.focus(HAND)
        today = as_date(page.get_attribute(HAND, "aria-valuetext"))
        page.keyboard.press("ArrowLeft")
        back = page.get_attribute(HAND, "aria-valuetext")
        assert back.startswith("As of ")
        assert today - as_date(back) == timedelta(days=1)
        page.keyboard.press("ArrowLeft")
        assert today - as_date(page.get_attribute(HAND, "aria-valuetext")) == timedelta(days=2)
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        assert as_date(page.get_attribute(HAND, "aria-valuetext")) == today
        assert page.get_attribute(HAND, "aria-valuetext").startswith("Now, ")
    finally:
        context.close()


@pytest.mark.parametrize(("zone", "moment"), NEAR_MIDNIGHT)
def test_a_release_counted_today_carries_todays_date(browser, base_url, zone, moment):
    context, page = at_moment(browser, base_url, zone, moment)
    try:
        today = text(page, "#orbit-dial .c-date")
        summary = text(page, "#orbit-asof")
        match = re.match(r"Today, (.+?): (\d+) releases? so far\.", summary)
        assert match, summary
        assert match.group(1) == today
        assert page.get_attribute(HAND, "aria-valuetext") == "Now, " + today
        # Every release counted as today is dated today on its notch and card, and no other is.
        dated_today = page.evaluate(
            "d => [...document.querySelectorAll('#orbit-dial .notch')]"
            ".filter(n => n.getAttribute('aria-label').includes(', ' + d)).length",
            today,
        )
        assert int(match.group(2)) == dated_today
        assert dated_today >= 1
        notch = page.locator("#orbit-dial .notch[aria-label*=', " + today + "']").first
        notch.focus()
        page.wait_for_selector("#orbit-card:not([hidden])")
        assert text(page, "#orbit-card .oc-date").startswith(today)
    finally:
        context.close()


def test_an_open_card_stays_open_when_only_the_clock_moves(page, base_url):
    open_front_page(page, base_url)
    show_stage(page)
    notch = page.locator("#orbit-dial .notch[aria-label*='23G90']").first
    box = notch.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_selector("#orbit-card:not([hidden])")
    opened = page.get_attribute("#orbit-card", "data-id")
    # The next polls bring the same releases, more than five minutes later each time.
    for minutes in (6, 12):
        page.evaluate(
            f"() => {{ const t = Date.parse('2026-10-12T12:00:00Z') + {minutes} * 60000;"
            " Date.now = () => t; return RO.refresh(); }"
        )
        page.wait_for_timeout(300)
        assert page.locator("#orbit-card").is_visible()
        assert page.get_attribute("#orbit-card", "data-id") == opened
    # A pinned card stays too.
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.move(1, 1)
    page.evaluate(
        "() => { const t = Date.parse('2026-10-12T12:20:00Z'); Date.now = () => t;"
        " return RO.refresh(); }"
    )
    page.wait_for_timeout(300)
    assert page.locator("#orbit-card").is_visible()
    assert page.get_attribute("#orbit-card", "data-id") == opened


def test_the_dial_has_one_notch_per_release_in_the_window(page, base_url):
    open_front_page(page, base_url)
    weeks = int(page.get_attribute("#orbit-dial", "data-weeks"))
    # The snapshot spans under 26 weeks of the fixed clock, so the default window stays.
    assert weeks == 26
    assert page.locator("#orbit-dial .ring").count() == len(FAMILIES)
    assert page.locator("#orbit-dial .notch").count() == in_window(weeks)
    assert page.locator("#orbit-dial .notch").count() > 0
    # One ring per family, the first family outermost.
    radii = page.evaluate(
        "() => [...document.querySelectorAll('#orbit-dial .ring')].map("
        "r => [r.getAttribute('data-family'), Number(r.getAttribute('r'))])"
    )
    assert [name for name, _ in radii] == FAMILIES
    assert [radius for _, radius in radii] == sorted((r for _, r in radii), reverse=True)


def test_the_dial_keeps_its_26_week_window_when_the_data_is_wider(page, base_url):
    data = json.loads(json.dumps(SNAPSHOT))
    dates = ("2026-01-12T17:00:00Z", "2025-03-05T00:00:36Z", "2024-06-01T00:00:00Z")
    for n, date in enumerate(dates):
        old = dict(data["releases"][-1])
        old["id"] = f"{old['id']}-old{n}"
        old["url"] = f"{old['url']}-old{n}"
        old["date"] = date
        data["releases"].append(old)
    serve(page, data)
    open_front_page(page, base_url)
    assert page.get_attribute("#orbit-dial", "data-weeks") == "26"
    # Older releases are in the data but are neither drawn nor counted on the dial.
    assert page.locator("#orbit-dial .notch").count() == in_window(26, data)
    assert in_window(26, data) == in_window(26)
    assert "26" in text(page, "#orbit-weeks")


def test_betas_are_shorter_and_thinner_than_releases_in_the_same_full_colour(page, base_url):
    open_front_page(page, base_url)
    rows = page.evaluate(
        """() => {
          const measure = (g) => {
            const line = g.querySelector('.nl');
            const style = getComputedStyle(line);
            return {
              length: Math.hypot(line.x1.baseVal.value - line.x2.baseVal.value,
                                 line.y1.baseVal.value - line.y2.baseVal.value),
              width: Number(line.getAttribute('stroke-width')),
              opaque: style.strokeOpacity === '1' && getComputedStyle(g).opacity === '1',
              inFamilyColour: style.stroke === getComputedStyle(g.closest('.lane')).color,
            };
          };
          const group = (kind) => [
            ...document.querySelectorAll("#orbit-dial .notch." + kind),
          ].map(measure);
          return { release: group('release'), beta: group('beta') };
        }"""
    )
    assert rows["release"] and rows["beta"]
    assert all(n["length"] > 0 for n in rows["release"] + rows["beta"])
    assert max(n["length"] for n in rows["beta"]) < min(n["length"] for n in rows["release"])
    assert max(n["width"] for n in rows["beta"]) < min(n["width"] for n in rows["release"])
    for note in rows["release"] + rows["beta"]:
        assert note["opaque"] and note["inFamilyColour"]


def test_a_notch_is_untested_until_a_verdict_exists(page, base_url):
    data = json.loads(json.dumps(SNAPSHOT))
    # Verdicts are for released builds, so these are two public releases inside the window.
    for family, status in (("iOS", "pass"), ("macOS", "fail")):
        next(r for r in data["releases"] if r["family"] == family and r["version"] == "27.0.1")[
            "status"
        ] = status
    serve(page, data)
    open_front_page(page, base_url)
    total = page.locator("#orbit-dial .notch").count()
    assert page.locator("#orbit-dial .notch[data-status='pass']").count() == 1
    assert page.locator("#orbit-dial .notch[data-status='fail']").count() == 1
    assert page.locator("#orbit-dial .mk-untested").count() == total - 2
    assert page.locator("#orbit-dial .mk-pass").count() == 1
    assert page.locator("#orbit-dial .mk-fail").count() == 1
    assert "validation passed" in page.get_attribute(
        "#orbit-dial .notch[data-status='pass']", "aria-label"
    )


def test_no_untested_label_shows_while_no_results_are_published(page, base_url):
    open_front_page(page, base_url)
    assert page.locator("#orbit-dial .notch").count() > 0
    assert page.locator("#orbit-dial .mk").count() == 0
    labels = page.eval_on_selector_all(
        "#orbit-dial .notch", "els => els.map(e => e.getAttribute('aria-label'))"
    )
    assert labels and not any("validation" in label or "untested" in label for label in labels)
    notch = page.locator("#orbit-dial .notch[aria-label*='24B5099f']").first
    notch.focus()
    page.wait_for_selector("#orbit-card:not([hidden])")
    card = page.locator("#orbit-card").inner_text()
    assert "untested" not in card.lower() and "validation" not in card.lower()
    assert " · " not in page.locator("#orbit-card .oc-date").inner_text()
    assert "untested" not in page.inner_text("body").lower()


def test_the_verdict_shows_on_the_notch_and_card_once_results_exist(page, base_url):
    data = json.loads(json.dumps(SNAPSHOT))
    next(r for r in data["releases"] if r["family"] == "iOS" and r["version"] == "27.0.1")[
        "status"
    ] = "pass"
    serve(page, data)
    open_front_page(page, base_url)
    assert page.locator("#orbit-dial .mk-pass").count() == 1
    assert page.locator("#orbit-dial .mk-untested").count() > 0
    notch = page.locator("#orbit-dial .notch[data-status='pass']")
    notch.focus()
    page.wait_for_selector("#orbit-card:not([hidden])")
    assert "passed" in page.locator("#orbit-card .oc-date").inner_text()


def test_the_dial_card_link_names_the_release(page, base_url):
    open_front_page(page, base_url)
    notch = page.locator("#orbit-dial .notch[aria-label*='24B5099f']").first
    notch.focus()
    page.wait_for_selector("#orbit-card:not([hidden])")
    link = page.locator("#orbit-card a.rel-apple")
    assert link.evaluate("a => a.firstChild.data") == "View release"
    name = link.evaluate("a => a.textContent")
    assert name.startswith("View release ") and name.count("(opens in a new tab)") == 1
    title = page.locator("#orbit-card .oc-title").inner_text()
    assert title in name


def test_a_pre_release_never_shows_a_verdict_even_if_the_data_carries_one(page, base_url):
    data = json.loads(json.dumps(SNAPSHOT))
    for r in data["releases"]:
        if r["stage"] != "release":
            r["status"] = "fail"
    assert any(r["stage"] != "release" for r in data["releases"])
    released = next(
        r for r in data["releases"] if r["family"] == "iOS" and r["version"] == "27.0.1"
    )
    released["status"] = "pass"
    serve(page, data)
    open_front_page(page, base_url)
    for stage in ("beta", "rc"):
        statuses = page.eval_on_selector_all(
            f"#orbit-dial .notch.{stage}", "els => els.map(e => e.getAttribute('data-status'))"
        )
        assert set(statuses) <= {"untested"}, stage
    assert page.locator("#orbit-dial .mk-fail").count() == 0
    assert page.locator("#orbit-dial .mk-pass").count() == 1
    assert page.locator("#orbit-dial .notch.beta .mk-untested").count() > 0


def test_a_release_without_a_build_still_shows_a_sigil_and_its_channel(page, base_url):
    page.goto(base_url + "/")
    page.wait_for_selector("#orbit-dial .notch")
    notch = page.locator("#orbit-dial .notch[aria-label*='SteamOS 3.8.28']").first
    notch.focus()
    page.wait_for_selector("#orbit-card:not([hidden])")
    card = page.locator("#orbit-card")
    page.wait_for_selector("#orbit-card .sigil svg")
    assert card.locator(".sigil").is_visible()
    assert card.locator(".sigil").get_attribute("data-build") == "SteamOS 3.8.28"
    words = card.inner_text()
    assert "Stable" in words and "No build number" not in words
    assert card.locator("a").get_attribute("href").startswith("https://")


def test_a_notch_opens_a_card_with_its_sigil_build_date_and_link(page, base_url):
    open_front_page(page, base_url)
    notch = page.locator("#orbit-dial .notch[aria-label*='24B5099f']").first
    assert notch.get_attribute("role") == "button"
    notch_id = notch.get_attribute("data-id")
    notch.focus()
    page.wait_for_selector("#orbit-card:not([hidden])")
    card = page.locator("#orbit-card")
    words = card.inner_text()
    assert "27.2 beta 3" in words and "24B5099f" in words and "Oct 5, 2026" in words
    assert card.locator(".sigil svg").count() == 1
    assert card.locator(".sigil").get_attribute("data-build") == "24B5099f"
    assert card.locator("a").get_attribute("href").startswith("https://developer.apple.com/")
    page.keyboard.press("Enter")  # pins the card
    page.mouse.move(1, 1)
    page.wait_for_timeout(500)
    assert page.locator("#orbit-card").is_visible()
    page.focus("#orbit-card a")
    assert page.locator("#orbit-card").is_visible()
    page.keyboard.press("Escape")
    assert page.locator("#orbit-card").is_hidden()
    # Focus goes back to the notch the card belonged to, not to the top of the page.
    assert page.evaluate("() => document.activeElement.getAttribute('data-id')") == notch_id
    assert page.locator("#orbit-dial .notch[tabindex='0']").get_attribute("data-id") == notch_id


def test_hovering_a_notch_shows_its_card(page, base_url):
    open_front_page(page, base_url)
    show_stage(page)
    notch = page.locator("#orbit-dial .notch[aria-label*='23G90']").first
    box = notch.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_selector("#orbit-card:not([hidden])")
    assert "23G90" in page.inner_text("#orbit-card")


def test_a_tap_on_a_notch_pins_its_card(browser, base_url):
    context = make_context(browser, base_url, width=390, has_touch=True)
    try:
        page = context.new_page()
        open_front_page(page, base_url)
        show_stage(page)
        box = page.locator("#orbit-dial .notch[aria-label*='24B5099f']").first.bounding_box()
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_selector("#orbit-card:not([hidden])")
        page.wait_for_timeout(400)
        assert page.locator("#orbit-card").is_visible()
    finally:
        context.close()


def test_the_dial_is_a_slider_and_the_notches_are_reachable_by_arrow_keys(page, base_url):
    open_front_page(page, base_url)
    hand = page.locator(HAND)
    assert hand.get_attribute("role") == "slider"
    assert hand.get_attribute("aria-label")
    assert hand.get_attribute("aria-valuetext") == "Now, Oct 12, 2026"
    assert hand.get_attribute("aria-valuemax") == "182"
    # One tab stop for all the notches; the arrow keys move between them.
    assert page.locator("#orbit-dial .notch[tabindex='0']").count() == 1
    page.locator("#orbit-dial .notch[tabindex='0']").focus()
    first = page.evaluate("() => document.activeElement.getAttribute('data-id')")
    page.keyboard.press("ArrowLeft")
    second = page.evaluate("() => document.activeElement.getAttribute('data-id')")
    assert first != second
    assert page.locator("#orbit-dial .notch[tabindex='0']").count() == 1


# --- the time machine -------------------------------------------------------------------


def test_keyboard_scrub_changes_the_grid_and_announces_then_back_to_now_restores(page, base_url):
    open_front_page(page, base_url)
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 27.0.1"
    assert page.get_attribute(f"{IOS} .sigil", "data-build") == "24A446"
    assert page.is_hidden("#orbit-back")
    assert page.is_visible(f"{IOS} [data-f=pre]")
    assert text(page, f"{IOS} [data-f=pre]").startswith("Next: 27.2 beta 3")

    page.focus(HAND)
    page.keyboard.press("PageDown")
    page.keyboard.press("PageDown")
    pending(page)
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Sep 28, 2026"
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 27.0.1"
    assert page.is_hidden(f"{IOS} [data-f=pre]")
    assert page.get_attribute(f"{IOS} .sigil", "data-build") == "24A446"
    assert "27.0.1" in text(page, "#ios [data-f=latest]")
    assert "Sep 28, 2026" in text(page, "#latest-asof")
    assert page.is_visible("#latest-asof")
    assert "Sep 28, 2026" in text(page, "#orbit-live")
    assert page.is_visible("#orbit-back")

    # Going back is only by the button: nothing springs on its own.
    page.wait_for_timeout(600)
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 27.0.1"
    page.click("#orbit-back")
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 27.0.1"
    assert page.is_visible(f"{IOS} [data-f=pre]")
    assert text(page, f"{IOS} [data-f=pre]").startswith("Next: 27.2 beta 3")
    assert page.get_attribute(f"{IOS} .sigil", "data-build") == "24A446"
    assert page.is_hidden("#orbit-back")
    assert page.is_hidden("#latest-asof")
    assert page.evaluate("() => document.activeElement.classList.contains('hand')")
    page.wait_for_function(
        "() => document.getElementById('orbit-live').textContent === 'Showing the latest releases.'"
    )
    assert page.get_attribute(HAND, "aria-valuetext") == "Now, Oct 12, 2026"


def test_the_page_follows_the_hand_when_the_window_moves_past_it(page, base_url):
    open_front_page(page, base_url)
    page.focus(HAND)
    page.keyboard.press("Home")
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Apr 13, 2026"
    # Three days later the window starts later than the day the hand was left on.
    page.evaluate(
        """() => {
          window.__days = [];
          document.addEventListener('ro:asof', (e) => window.__days.push(e.detail.t));
          document.activeElement.blur();
          const t = Date.parse('2026-10-15T12:00:00Z');
          Date.now = () => t;
          RO.refresh();
        }"""
    )
    page.wait_for_function("() => window.__days.length > 0")
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Apr 16, 2026"
    assert "Apr 16, 2026" in text(page, "#latest-asof")


def test_a_family_id_with_a_quote_does_not_stop_the_cadence_row(page, base_url):
    odd = dict(next(r for r in SNAPSHOT["releases"] if r["vendor"] == "apple"))
    odd.update(
        id=odd["id"] + "-odd",
        url=odd["url"] + "-odd",
        family='Odd"One\\',
        date="2026-10-11T00:00:00Z",
    )
    data = json.loads(json.dumps(SNAPSHOT))
    data["releases"].insert(0, odd)
    serve(page, data)
    # Without the families config the ids come straight from the release data.
    page.route("**/data/families.json", lambda route: route.fulfill(status=404, body="no"))
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    open_front_page(page, base_url)
    page.wait_for_selector("#cadence li")
    # The fallback config lists Apple only, so only Apple families are shown.
    names = {r["family"] for r in data["releases"] if r["vendor"] == "apple"}
    assert page.locator("#cadence li").count() == len(names)
    assert page.locator("#orbit-dial .ring.breath").count() >= 1
    assert not [e for e in errors if "selector" in e], errors


def test_the_hand_moves_by_a_day_a_week_and_to_the_ends(page, base_url):
    open_front_page(page, base_url)
    page.focus(HAND)
    page.keyboard.press("ArrowLeft")
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Oct 11, 2026"
    page.keyboard.press("ArrowRight")
    assert page.get_attribute(HAND, "aria-valuetext") == "Now, Oct 12, 2026"
    page.keyboard.press("ArrowRight")  # nothing lies beyond now
    assert page.get_attribute(HAND, "aria-valuetext") == "Now, Oct 12, 2026"
    page.keyboard.press("PageDown")
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Oct 5, 2026"
    page.keyboard.press("PageUp")
    assert page.get_attribute(HAND, "aria-valuetext") == "Now, Oct 12, 2026"
    page.keyboard.press("Home")
    assert int(page.get_attribute(HAND, "aria-valuenow")) <= 1
    # Before the first release the card says so, and its sigil row goes.
    assert text(page, f"{IOS} [data-f=ver]") == "No release yet"
    assert page.is_hidden(f"{IOS} .rel-sig")
    page.keyboard.press("End")
    assert page.get_attribute(HAND, "aria-valuetext") == "Now, Oct 12, 2026"
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 27.0.1"


def test_the_hand_can_be_dragged_and_stays_where_it_is_put(page, base_url):
    open_front_page(page, base_url)
    show_stage(page)
    box = page.locator("#orbit-stage").bounding_box()
    scale = box["width"] / 660
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    # From the knob at 12 o'clock, anticlockwise to 9 o'clock: three quarters of the window.
    page.mouse.move(cx, cy - 292 * scale)
    page.mouse.down()
    page.mouse.move(cx - 150 * scale, cy - 160 * scale, steps=8)
    page.mouse.move(cx - 220 * scale, cy, steps=8)
    page.mouse.up()
    assert page.is_visible("#orbit-back")
    assert 133 <= int(page.get_attribute(HAND, "aria-valuenow")) <= 140
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 18.7.10"
    page.wait_for_timeout(500)
    assert page.is_visible("#orbit-back")
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 18.7.10"
    page.click("#orbit-back")
    assert text(page, f"{IOS} [data-f=ver]") == "iOS 27.0.1"


def release_of(family: str, version: str):
    return next(
        r for r in SNAPSHOT["releases"] if r["family"] == family and r["version"] == version
    )


def centre_of(page, release_id):
    return page.evaluate(
        """(id) => {
          const g = [...document.querySelectorAll('#orbit-dial .notch')]
            .find((n) => n.getAttribute('data-id') === id);
          const b = g.getBoundingClientRect();
          return [b.x + b.width / 2, b.y + b.height / 2];
        }""",
        release_id,
    )


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_the_hands_grab_area_is_at_least_44_css_pixels(browser, base_url, width):
    context = make_context(browser, base_url, width=width)
    try:
        page = context.new_page()
        open_front_page(page, base_url)
        assert page.locator(f"{HAND} .hit").count() == 1, "only the knob takes the pointer"
        box = page.locator(f"{HAND} .hit").bounding_box()
        assert box["width"] >= 43.9 and box["height"] >= 43.9
    finally:
        context.close()


def test_a_notch_under_the_hand_can_still_be_hovered(page, base_url):
    open_front_page(page, base_url)
    page.focus(HAND)
    page.keyboard.press("PageDown")
    page.keyboard.press("PageDown")
    pending(page)
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Sep 28, 2026"
    show_stage(page)
    target = release_of("macOS", "27.0.1")
    x, y = centre_of(page, target["id"])
    # The hand points at the day the release landed; it must not sit on top of the notch.
    assert page.evaluate("([x, y]) => !!document.elementFromPoint(x, y).closest('.notch')", [x, y])
    page.mouse.move(x, y)
    page.wait_for_selector("#orbit-card:not([hidden])")
    assert page.get_attribute("#orbit-card", "data-id") == target["id"]


def stacked_releases():
    """Groups of releases of one family stamped at the same moment, inside the window."""
    start = NOW - timedelta(weeks=26)
    groups: dict = {}
    for r in SNAPSHOT["releases"]:
        if r["family"] in FAMILIES and start <= when(r["date"]) <= NOW:
            groups.setdefault((r["family"], r["date"]), []).append(r)
    return [g for g in groups.values() if len(g) > 1]


def test_releases_stamped_at_one_moment_each_have_their_own_notch_to_open(page, base_url):
    stacks = stacked_releases()
    assert stacks, "the snapshot is expected to hold several same-moment releases"
    open_front_page(page, base_url)
    show_stage(page)
    for group in stacks:
        centres = [centre_of(page, r["id"]) for r in group]
        for i, a in enumerate(centres):
            for b in centres[i + 1 :]:
                assert abs(a[0] - b[0]) + abs(a[1] - b[1]) > 4, "the notches overlap"
        for release, (x, y) in zip(group, centres, strict=True):
            page.mouse.move(1, 1)
            page.mouse.move(x, y)
            page.wait_for_function(
                "(id) => document.getElementById('orbit-card').getAttribute('data-id') === id",
                arg=release["id"],
            )


def test_hovering_the_knob_opens_the_notch_beneath_it(page, base_url):
    open_front_page(page, base_url)
    page.focus(HAND)
    page.keyboard.press("PageDown")
    page.keyboard.press("PageDown")
    pending(page)
    show_stage(page)
    knob = page.locator(f"{HAND} .hit").bounding_box()
    page.mouse.move(knob["x"] + knob["width"] / 2, knob["y"] + knob["height"] / 2)
    page.wait_for_selector("#orbit-card:not([hidden])")
    assert page.get_attribute("#orbit-card", "data-id") == release_of("iOS", "27.0.1")["id"]


# --- reduced motion, the effects and the fallback --------------------------------------


def test_reduced_motion_has_no_animation_and_no_effects_module_or_canvas(page, base_url):
    open_front_page(page, base_url)
    # Long enough for the idle callback that would load the effects (its timeout is 3 s).
    page.wait_for_timeout(3600)
    loaded = page.evaluate("() => performance.getEntriesByType('resource').map(e => e.name)")
    assert not [name for name in loaded if re.search(r"/(fx|aurora)\.js$", name)]
    assert page.locator(".aurora canvas").count() == 0
    assert page.evaluate("() => document.documentElement.className.includes('fx-')") is False
    moving = page.evaluate(
        """() => [...document.querySelectorAll('body *')].filter((el) => {
          const s = getComputedStyle(el);
          return (s.animationName !== 'none' && parseFloat(s.animationDuration) > 0) ||
            s.transitionDuration.split(',').some((d) => parseFloat(d) > 0);
        }).map((el) => el.tagName + '.' + String(el.getAttribute('class')))"""
    )
    assert moving == []
    flat = "() => getComputedStyle(document.getElementById('orbit-dial')).transform"
    assert page.evaluate(flat) == "none"


def test_without_webgl_the_css_gradient_stays_and_nothing_logs_an_error(browser, base_url):
    context = make_context(browser, base_url, motion="no-preference", scripts=[NO_WEBGL])
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        open_front_page(page, base_url)
        # aurora.js asks for a WebGL context when it runs, which the init script records.
        page.wait_for_function("() => window.__webglProbed === true", timeout=15000)
        page.wait_for_load_state("networkidle")
        assert page.locator(".aurora canvas").count() == 0
        shown = "() => getComputedStyle(document.querySelector('.aurora i')).display"
        assert page.evaluate(shown) != "none"
        assert errors == []
        assert page.evaluate("() => window.__csp") == []
    finally:
        context.close()


def test_the_effects_load_after_the_page_and_the_page_stays_clean_while_they_run(browser, base_url):
    context = make_context(browser, base_url, motion="no-preference", scripts=[MANY_CORES])
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        open_front_page(page, base_url)
        # Not part of the first paint: the effects module is not in the page's own scripts.
        html = page.request.get(base_url + "/").text()
        assert "fx.js" not in html and "aurora.js" not in html
        page.wait_for_function(
            "() => performance.getEntriesByType('resource').some(e => /\\/fx\\.js$/.test(e.name))",
            timeout=15000,
        )
        page.wait_for_function("() => document.documentElement.classList.contains('fx-refract')")
        assert not page.evaluate("() => document.documentElement.classList.contains('fx-glass')")
        # Use the page: a card, the hand, a hover, a scroll away and back.
        show_stage(page)
        page.locator("#orbit-dial .notch").first.focus()
        page.keyboard.press("Enter")
        page.focus(HAND)
        page.keyboard.press("PageDown")
        page.locator(f"{IOS}").scroll_into_view_if_needed()
        page.locator(IOS).hover(position={"x": 40, "y": 40})
        page.wait_for_timeout(300)
        mx = page.evaluate(
            "() => document.querySelector(\"#latest-grid [data-family='iOS']\")"
            ".style.getPropertyValue('--mx')"
        )
        assert mx == ""
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_function("() => window.scrollY === 0")
        page.wait_for_load_state("networkidle")
        assert errors == []
        assert page.evaluate("() => window.__csp") == []
    finally:
        context.close()


def test_turning_on_reduce_motion_after_load_stops_the_effects(browser, base_url):
    context = make_context(browser, base_url, motion="no-preference", scripts=[MANY_CORES])
    try:
        page = context.new_page()
        open_front_page(page, base_url)
        page.wait_for_function(
            "() => document.documentElement.classList.contains('fx-refract')", timeout=15000
        )
        has_webgl = page.evaluate("() => !!document.createElement('canvas').getContext('webgl')")
        if not has_webgl:
            pytest.skip("this browser has no WebGL, so there is no aurora to stop")
        page.wait_for_selector(".aurora canvas", state="attached", timeout=15000)
        page.emulate_media(reduced_motion="reduce")
        page.wait_for_function("() => !document.documentElement.className.includes('fx-')")
        page.wait_for_selector(".aurora canvas", state="detached")
        assert page.locator(".aurora.gl").count() == 0
    finally:
        context.close()


# Frames far apart, as on the slowest phones: about four in the aurora's first second.
SLOW_FRAMES = """
window.requestAnimationFrame = (cb) => setTimeout(() => cb(performance.now()), 250);
"""


def test_a_device_that_draws_only_a_few_frames_in_the_first_second_loses_the_aurora(
    browser, base_url
):
    context = make_context(
        browser, base_url, motion="no-preference", scripts=[MANY_CORES, SLOW_FRAMES]
    )
    try:
        page = context.new_page()
        page.goto(base_url + "/")
        try:
            page.wait_for_selector(".aurora canvas", state="attached", timeout=15000)
        except Exception:
            pytest.skip("this browser has no WebGL, so there is no aurora to judge")
        page.wait_for_selector(".aurora canvas", state="detached", timeout=15000)
        assert page.locator(".aurora.gl").count() == 0
    finally:
        context.close()


def test_the_dial_tilts_back_as_it_scrolls_away_and_is_flat_while_in_view(browser, base_url):
    context = make_context(browser, base_url, motion="no-preference")
    try:
        page = context.new_page()
        open_front_page(page, base_url)
        flat = "() => getComputedStyle(document.getElementById('orbit-dial')).transform"
        show_stage(page)
        page.wait_for_timeout(200)
        assert page.evaluate(flat) in {"none", "matrix(1, 0, 0, 1, 0, 0)"}
        page.evaluate(
            "() => window.scrollTo(0, document.getElementById('orbit-stage')"
            ".getBoundingClientRect().bottom + scrollY + 300)"
        )
        # Scroll-driven where the browser has it; otherwise a class set by the effects module.
        page.wait_for_function(
            "() => getComputedStyle(document.getElementById('orbit-dial')).transform"
            ".startsWith('matrix3d')",
            timeout=15000,
        )
    finally:
        context.close()


# --- the lazily loaded sigil rule and cadence ----------------------------------------------

OTHER_BUILD = "UP1A.231005.007"
FAILED_REQUEST = "Failed to load resource"


def with_other_build(family="iOS"):
    """The snapshot with the newest stable release of a family on a non-Apple build string."""
    data = json.loads(json.dumps(SNAPSHOT))
    stable = (r for r in data["releases"] if r["family"] == family and r["stage"] == "release")
    newest = max(stable, key=lambda r: r["date"])
    newest["build"] = OTHER_BUILD
    return data


def test_a_non_apple_build_draws_a_generic_sigil_once_its_rule_has_loaded(page, base_url):
    serve(page, with_other_build())
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(base_url + "/")
    page.wait_for_selector(f"{IOS} .sigil svg")
    assert page.get_attribute(f"{IOS} .sigil", "data-build") == OTHER_BUILD
    assert page.evaluate("() => typeof window.Sigil.generic") == "function"
    page.wait_for_function(
        "(sel) => /^Build sigil: \\d/.test(document.querySelector(sel).textContent)",
        arg=f"{IOS} [data-f=sigtxt]",
    )
    assert page.is_visible(f"{IOS} .rel-sig")
    assert errors == []


def test_a_blocked_generic_rule_leaves_the_build_string_and_stops_waiting(page, base_url):
    serve(page, with_other_build())
    requests = []
    page.route(
        "**/assets/sigil-generic.js",
        lambda route: (requests.append(route.request.url), route.abort())[1],
    )
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(base_url + "/")
    page.wait_for_selector("#orbit-dial .notch")
    page.wait_for_function(
        "([sel, build]) => document.querySelector(sel).textContent === build",
        arg=[f"{IOS} .sigil", OTHER_BUILD],
    )
    assert page.locator(f"{IOS} .sigil svg").count() == 0
    assert text(page, f"{IOS} [data-f=sigtxt]") == ""
    assert page.evaluate("() => typeof window.Sigil.generic") == "undefined"
    # The browser logs the aborted request itself; that is the one thing ignored here.
    assert [e for e in errors if FAILED_REQUEST not in e] == [], errors
    assert requests, "the generic rule was never requested"


def with_only_other_builds(family="iOS"):
    """The snapshot with every build of a family non-Apple, each one different."""
    data = json.loads(json.dumps(SNAPSHOT))
    for number, release in enumerate(r for r in data["releases"] if r["family"] == family):
        if release.get("build"):
            release["build"] = f"UP1A.231005.{number:03d}"
    return data


def test_a_failed_generic_rule_is_requested_once_however_often_the_sigil_redraws(page, base_url):
    serve(page, with_only_other_builds())
    requests = []
    page.route(
        "**/assets/sigil-generic.js",
        lambda route: (requests.append(route.request.url), route.abort())[1],
    )
    page.goto(base_url + "/")
    page.wait_for_selector("#orbit-dial .notch")
    host = f"{IOS} .sigil"
    page.wait_for_function(
        "(sel) => /^UP1A/.test(document.querySelector(sel).textContent)", arg=host
    )
    first = page.text_content(host)
    # From here on the fallback text must never leave the host, not even for a moment.
    page.evaluate(
        """(sel) => {
          const host = document.querySelector(sel);
          window.__gaps = 0;
          new MutationObserver(() => {
            if (!host.textContent) window.__gaps++;
          }).observe(host, { childList: true, characterData: true, subtree: true });
        }""",
        host,
    )
    page.focus(HAND)
    seen = [first]
    # 27.0.1 stays the headline until the third step back; the next two reach 18.7.10.
    for steps in (3, 2):
        hand_was = page.get_attribute(HAND, "aria-valuetext")
        for _ in range(steps):
            page.keyboard.press("PageDown")
        page.wait_for_function(
            "([sel, was]) => document.querySelector(sel).getAttribute('aria-valuetext') !== was",
            arg=[HAND, hand_was],
        )
        page.wait_for_function(
            "([sel, was]) => document.querySelector(sel).textContent !== was",
            arg=[host, seen[-1]],
        )
        seen.append(page.text_content(host))
    assert len(set(seen)) == 3, seen
    assert all(item.startswith("UP1A") for item in seen), seen
    assert page.locator(f"{IOS} .sigil svg").count() == 0
    assert len(requests) == 1, requests
    assert page.locator("script[src$='sigil-generic.js']").count() == 0
    assert page.evaluate("() => window.__gaps") == 0


def test_a_late_generic_rule_does_not_repaint_a_card_the_hand_has_moved_off(page, base_url):
    serve(page, with_other_build())
    held = []
    page.route("**/assets/sigil-generic.js", lambda route: held.append(route))
    page.goto(base_url + "/")
    page.wait_for_selector("#orbit-dial .notch")
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(100)
    assert held, "sigil-generic.js was never requested"
    assert page.get_attribute(f"{IOS} .sigil", "data-build") is None
    page.focus(HAND)
    for _ in range(3):
        page.keyboard.press("PageDown")
    pending(page)
    apple = "23G90"
    assert page.get_attribute(f"{IOS} .sigil", "data-build") == apple
    held[0].continue_()
    page.wait_for_function("() => typeof window.Sigil.generic === 'function'")
    # Give the late rule's queued repaints the chance to run before looking.
    page.wait_for_timeout(300)
    assert page.get_attribute(f"{IOS} .sigil", "data-build") == apple
    assert page.locator(f"{IOS} .sigil svg").count() == 1
    assert text(page, f"{IOS} [data-f=build]") == "Build " + apple
    assert re.match(r"^Build sigil: \d", text(page, f"{IOS} [data-f=sigtxt]"))


def test_the_cadence_row_starts_on_the_day_the_hand_points_at_after_a_late_load(page, base_url):
    held = []
    page.route("**/assets/cadence.js", lambda route: held.append(route))
    open_front_page(page, base_url)
    page.focus(HAND)
    page.keyboard.press("PageDown")
    page.keyboard.press("PageDown")
    pending(page)
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Sep 28, 2026"
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(100)
    assert held, "cadence.js was never requested"
    assert page.locator("#cadence li").count() == 0
    held[0].continue_()
    page.wait_for_selector("#cadence li")
    as_of = datetime(2026, 9, 28, 23, 59, 59, tzinfo=timezone.utc)  # noqa: UP017
    days = sorted(
        {
            when(r["date"]).date()
            for r in SNAPSHOT["releases"]
            if r["family"] == "iOS" and when(r["date"]) <= as_of
        }
    )
    since = (as_of.date() - days[-1]).days
    ios_row = text(page, "#cadence li.fam-ios")
    assert f"last {since} day" in ios_row, ios_row


# --- the freshness line ------------------------------------------------------------------

NOTE = "#data-note"
LIVE = dict(SNAPSHOT, snapshot=False, stale=False, fetchedAt="2026-10-12T11:55:00Z")
SAVED = dict(SNAPSHOT, snapshot=True, stale=True, fetchedAt="2026-09-20T12:00:00Z")
# A saved copy that is consistent: it holds nothing newer than the day it was fetched.
OLD_COPY = dict(
    SAVED, releases=[r for r in SNAPSHOT["releases"] if when(r["date"]) <= when(SAVED["fetchedAt"])]
)


def note_text(page, base_url, path):
    page.goto(base_url + path)
    page.wait_for_function(
        "(sel) => document.querySelector(sel).textContent.trim() !== ''", arg=NOTE
    )
    return text(page, NOTE)


@pytest.mark.parametrize("path", ["/", "/timeline/", "/compare/"])
def test_live_data_says_when_it_was_checked(page, base_url, path):
    serve(page, LIVE)
    assert note_text(page, base_url, path) == "Data checked 5 minutes ago."
    assert page.get_attribute(f"{NOTE} time", "datetime") == "2026-10-12T11:55:00.000Z"
    assert "old" not in (page.get_attribute(NOTE, "class") or "").split()


@pytest.mark.parametrize("path", ["/", "/timeline/", "/compare/"])
def test_a_saved_copy_is_named_with_the_day_it_is_from(page, base_url, path):
    serve(page, SAVED)
    expected = "Live source unavailable, showing the saved copy from Sep 20, 2026."
    assert note_text(page, base_url, path) == expected
    assert page.get_attribute(f"{NOTE} time", "datetime") == "2026-09-20T12:00:00.000Z"
    assert "old" in page.get_attribute(NOTE, "class").split()


def test_a_failed_poll_after_a_good_load_says_so_and_recovery_restores_it(page, base_url):
    answers = {"status": 200}

    def answer(route):
        if answers["status"] == 200:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(LIVE))
        else:
            route.fulfill(status=answers["status"], body="down")

    page.route("**/api/releases.json", answer)
    assert note_text(page, base_url, "/timeline/") == "Data checked 5 minutes ago."
    answers["status"] = 503
    page.evaluate("() => RO.refresh()")
    page.wait_for_selector(f"{NOTE}.old")
    expected = "Live source unavailable, showing the last data, checked 5 minutes ago."
    assert text(page, NOTE) == expected
    assert page.get_attribute(f"{NOTE} time", "datetime") == "2026-10-12T11:55:00.000Z"
    answers["status"] = 200
    page.evaluate("() => RO.refresh()")
    page.wait_for_selector(f"{NOTE}:not(.old)")
    assert text(page, NOTE) == "Data checked 5 minutes ago."


def test_the_freshness_line_keeps_its_space_so_nothing_shifts(page, base_url):
    serve(page, LIVE)
    note_text(page, base_url, "/timeline/")
    assert page.evaluate("(sel) => document.querySelector(sel).offsetHeight", NOTE) >= 40


def test_the_freshness_line_gives_its_space_back_when_nothing_loads(page, base_url):
    page.route("**/api/releases.json", lambda route: route.fulfill(status=500, body="no"))
    page.route("**/data/releases.json", lambda route: route.fulfill(status=500, body="no"))
    page.goto(base_url + "/timeline/")
    page.wait_for_selector(f"{NOTE}.none", state="attached")
    assert page.evaluate("(sel) => document.querySelector(sel).offsetHeight", NOTE) == 0


def last_ios_days(as_of):
    days = sorted(
        {
            when(r["date"]).date()
            for r in SNAPSHOT["releases"]
            if r["family"] == "iOS" and when(r["date"]) <= as_of
        }
    )
    return (as_of.date() - days[-1]).days


def test_cadence_counts_from_the_fetch_time_of_a_saved_copy(page, base_url):
    serve(page, OLD_COPY)
    open_front_page(page, base_url)
    page.wait_for_selector("#cadence li.fam-ios")
    saved = last_ios_days(when(SAVED["fetchedAt"]).replace(hour=23, minute=59, second=59))
    ios_row = text(page, "#cadence li.fam-ios")
    assert f"last {saved} day" in ios_row, ios_row
    # Counted from today it would read differently, which is what this test guards against.
    assert saved != last_ios_days(NOW)


def test_the_time_machine_never_counts_more_days_than_a_saved_copy_does_at_now(page, base_url):
    serve(page, OLD_COPY)
    open_front_page(page, base_url)
    page.wait_for_selector("#cadence li.fam-ios")
    before = text(page, "#cadence li.fam-ios")
    page.focus(HAND)
    page.keyboard.press("ArrowLeft")
    pending(page)
    assert page.get_attribute(HAND, "aria-valuetext") == "As of Oct 11, 2026"
    assert text(page, "#cadence li.fam-ios") == before


def test_a_release_newer_than_the_saved_copys_date_is_still_counted(page, base_url):
    # One source fell back to an old copy, so the answer is stale with an old fetchedAt.
    newest = next(r for r in SNAPSHOT["releases"] if r["family"] == "iOS")
    fresh = dict(newest, id=newest["id"] + "-live", version="27.9", date="2026-10-12T09:00:00Z")
    fresh["url"] = newest["url"] + "-live"
    mixed = dict(SAVED, releases=[fresh] + SNAPSHOT["releases"])
    serve(page, mixed)
    open_front_page(page, base_url)
    page.wait_for_selector("#cadence li.fam-ios")
    ios_row = text(page, "#cadence li.fam-ios")
    assert "last 0 days ago" in ios_row, ios_row


def test_cadence_counts_from_now_for_live_data(page, base_url):
    serve(page, LIVE)
    open_front_page(page, base_url)
    page.wait_for_selector("#cadence li.fam-ios")
    live = last_ios_days(NOW)
    assert f"last {live} day" in text(page, "#cadence li.fam-ios")


# --- layout and security ---------------------------------------------------------------


def test_nothing_scrolls_sideways_at_320_with_a_card_open_and_the_hand_moved(browser, base_url):
    context = make_context(browser, base_url, width=320)
    try:
        page = context.new_page()
        open_front_page(page, base_url)
        wide = "() => document.documentElement.scrollWidth"
        assert page.evaluate(wide) <= 320
        page.locator("#orbit-dial .notch").last.focus()
        page.keyboard.press("Enter")
        page.wait_for_selector("#orbit-card:not([hidden])")
        assert page.evaluate(wide) <= 320
        card = page.locator("#orbit-card").bounding_box()
        stage = page.locator("#orbit-stage").bounding_box()
        assert card["x"] >= stage["x"] - 1
        assert card["x"] + card["width"] <= stage["x"] + stage["width"] + 1
        page.focus(HAND)
        page.keyboard.press("PageDown")
        page.keyboard.press("PageDown")
        pending(page)
        assert page.evaluate(wide) <= 320
        assert page.evaluate("() => window.__csp") == []
    finally:
        context.close()


# --- the first seconds: nothing blinks ---------------------------------------------------

# Installed before the page runs. It records, from the first byte, the child-list changes in
# the parts of the page a refresh could redraw, every real change of data-theme, the first
# paint, the cumulative layout shift, how far the buttons under the newest list ever move, and
# the fastest a ring's opacity changes per second (a ring that breathes moves slowly, a restart
# jumps by a half in one frame).
WATCH = """
(() => {
  const SEL = '#orbit-dial, #cadence, #latest-grid, #newest';
  const w = (window.__watch = {
    mutations: [], themes: [], paintAt: null, cls: 0, clsSeen: false, jump: 0, moved: 0,
  });
  const owner = (node) => {
    const el = node.nodeType === 1 ? node : node.parentElement;
    return el && el.closest ? el.closest(SEL) : null;
  };
  const note = (records) => {
    for (const r of records) {
      const host = owner(r.target);
      const t = r.target.nodeType === 1 ? r.target : r.target.parentElement;
      // The relative-time clock (releases.js tick) rewrites these every minute: not a repaint.
      if (t && t.closest && t.closest('time[data-rel]')) continue;
      if (host && (r.addedNodes.length || r.removedNodes.length)) {
        w.mutations.push({
          host: host.id, direct: r.target === host,
          added: r.addedNodes.length, removed: r.removedNodes.length,
        });
      }
    }
  };
  const nodes = new MutationObserver(note);
  nodes.observe(document, { childList: true, subtree: true });
  w.take = () => note(nodes.takeRecords());
  new MutationObserver((records) => {
    const root = document.documentElement;
    const mine = records.filter((r) => r.target === root);
    mine.forEach((r, i) => {
      const to = i + 1 < mine.length ? mine[i + 1].oldValue : root.getAttribute('data-theme');
      if (to !== r.oldValue) w.themes.push({ from: r.oldValue, to, at: performance.now() });
    });
  }).observe(document, {
    attributes: true, subtree: true, attributeOldValue: true, attributeFilter: ['data-theme'],
  });
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) if (e.name === 'first-paint') w.paintAt = e.startTime;
    }).observe({ type: 'paint', buffered: true });
  } catch (e) { /* no paint timing: the paint is not compared */ }
  try {
    const shifts = new PerformanceObserver((list) => {
      for (const e of list.getEntries()) if (!e.hadRecentInput) w.cls += e.value;
    });
    shifts.observe({ type: 'layout-shift', buffered: true });
    w.clsSeen = true;
    w.take_cls = () => {
      for (const e of shifts.takeRecords()) if (!e.hadRecentInput) w.cls += e.value;
    };
  } catch (e) { w.take_cls = () => {}; }
  const last = {};
  let lastAt = null;
  let actionsTop = null;
  const sample = (at) => {
    // Per second, so a slow frame (a busy runner) does not look like a restart.
    const dt = lastAt === null ? null : Math.max((at - lastAt) / 1000, 0.008);
    document.querySelectorAll('.ring').forEach((ring) => {
      const id = ring.getAttribute('data-family');
      const opacity = parseFloat(getComputedStyle(ring).opacity);
      if (id in last && dt !== null) {
        w.jump = Math.max(w.jump, Math.abs(opacity - last[id]) / dt);
      }
      last[id] = opacity;
    });
    lastAt = at;
    const actions = document.querySelector('.actions');
    if (actions) {
      const top = actions.getBoundingClientRect().top + window.scrollY;
      if (actionsTop === null) actionsTop = top;
      w.moved = Math.max(w.moved, Math.abs(top - actionsTop));
    }
    requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
})();
"""
# A theme that does not depend on the hour the test runs at.
PIN_DAY = "try { localStorage.setItem('theme', 'day'); } catch (e) { /* none */ }"
# The state to compare with once the page has settled: the nodes of the dial, the card's host
# and the breathing of the rings.
MARK = """
() => {
  __watch.take();
  __watch.mutations.length = 0;
  __watch.jump = 0;
  const dial = document.getElementById('orbit-dial');
  window.__before = {
    layers: [...dial.children],
    hand: dial.querySelector('.hand'),
    card: document.getElementById('orbit-card'),
    rings: [...dial.querySelectorAll('.ring')],
    breathe: document.getAnimations()
      .filter((a) => a.animationName === 'breathe')
      .map((a) => ({ a, t: Number(a.currentTime) })),
  };
}
"""
REPORT = """
() => {
  __watch.take();
  const dial = document.getElementById('orbit-dial');
  const b = window.__before;
  return {
    mutations: __watch.mutations.slice(),
    layers: b.layers.length === dial.children.length
      && b.layers.every((layer, i) => dial.children[i] === layer),
    hand: dial.querySelector('.hand') === b.hand,
    card: document.getElementById('orbit-card') === b.card,
    rings: b.rings.every((ring) => ring.isConnected),
    notches: dial.querySelectorAll('.notch').length,
    born: document.querySelectorAll('.sigil-svg.birth').length,
    drawing: document.getAnimations()
      .filter((a) => /^sigil-/.test(a.animationName || '')).length,
    breathing: b.breathe.every(
      ({ a, t }) => a.effect && a.effect.target.isConnected && Number(a.currentTime) >= t
    ),
    breathers: b.breathe.length,
    jump: __watch.jump,
  };
}
"""
# A ring's opacity may change by this much per second (the fastest breath, a 2 s period with
# ease-in-out, peaks near 0.9 per second); a restart moves it by a half in one frame, about 30.
MAX_RATE = 2
# The buttons under the newest list may move by this many pixels once the data lands.
MAX_MOVE = 1
CLS_LIMIT = 0.02
EXTRA_ID = "https://developer.apple.com/news/releases/?id=orbit-test-extra"


def serve_live(page, answers):
    """Answer /api/releases.json with whatever answers["data"] holds now."""
    page.route(
        "**/api/releases.json",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(answers["data"])
        ),
    )


def with_extra_release():
    """The snapshot plus an older iOS release (so no card changes) and a newer fetchedAt."""
    data = json.loads(json.dumps(SNAPSHOT))
    assert EXTRA_ID not in {r["id"] for r in data["releases"]}, "the id must be new"
    source = [r for r in data["releases"] if r["family"] == "iOS"][2]
    extra = dict(source, id=EXTRA_ID, url=source["url"] + "&extra=1", date="2026-09-08T17:30:00Z")
    data["releases"] = sorted([*data["releases"], extra], key=lambda r: r["date"], reverse=True)
    data["fetchedAt"] = "2026-10-12T11:59:00Z"
    return data


def frames(page):
    """Two frames, so what a script queued has run and been styled."""
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def settled(page):
    """Past the first seconds' own work: every card has its sigil (a build that is not an Apple
    one waits for its rule), the cadence row is filled and the rings breathe (those load once
    the page has painted, within about 1.5 s)."""
    page.wait_for_function(
        "() => [...document.querySelectorAll('#latest-grid [data-family]')].every((card) =>"
        " !card.querySelector('[data-f=build]').textContent"
        " || card.querySelector('[data-f=sigil] svg'))",
        timeout=15000,
    )
    page.wait_for_selector("#cadence li", timeout=15000)
    page.wait_for_function(
        "() => document.getAnimations().some((a) => a.animationName === 'breathe')",
        timeout=15000,
    )
    frames(page)


def refresh(page):
    page.evaluate("() => RO.refresh()")
    frames(page)


def test_a_refresh_with_new_data_patches_the_dial_and_replays_nothing(browser, base_url):
    changed = with_extra_release()
    assert in_window(26, changed) == in_window(26) + 1
    context = make_context(browser, base_url, motion="no-preference", scripts=[WATCH])
    try:
        page = context.new_page()
        answers = {"data": SNAPSHOT}
        serve_live(page, answers)
        open_front_page(page, base_url)
        settled(page)
        page.evaluate(MARK)
        before = page.locator("#orbit-dial .notch").count()
        assert before == in_window(26)
        answers["data"] = changed
        page.evaluate("() => RO.refresh()")
        page.wait_for_function(
            "n => document.querySelectorAll('#orbit-dial .notch').length === n",
            arg=before + 1,
            timeout=15000,
        )
        frames(page)
        report = page.evaluate(REPORT)
        # The new notch went in, and nothing else of the dial was taken out and put back.
        assert any(m["host"] == "orbit-dial" and m["added"] for m in report["mutations"])
        assert [m for m in report["mutations"] if m["host"] == "orbit-dial" and m["direct"]] == []
        assert report["layers"], "a layer of the dial was replaced"
        assert report["hand"] and report["card"] and report["rings"]
        assert report["notches"] == before + 1
        # No intro replays: no sigil draws itself in, and no ring starts breathing again.
        assert report["born"] == 0
        assert report["drawing"] == 0
        assert report["breathers"] >= 1
        assert report["breathing"], "a ring's breathing was restarted"
        assert report["jump"] < MAX_RATE
    finally:
        context.close()


def test_the_same_data_again_changes_nothing_on_the_page(browser, base_url):
    context = make_context(browser, base_url, motion="no-preference", scripts=[WATCH])
    try:
        page = context.new_page()
        answers = {"data": SNAPSHOT}
        serve_live(page, answers)
        open_front_page(page, base_url)
        settled(page)
        page.evaluate(MARK)
        # What the next poll brings is the same list of releases, fetched a minute later.
        answers["data"] = dict(SNAPSHOT, fetchedAt="2026-10-12T11:59:00Z")
        refresh(page)
        refresh(page)
        report = page.evaluate(REPORT)
        # Not one node added to or removed from the dial, the cadence row or the cards.
        assert report["mutations"] == []
        assert report["layers"] and report["hand"] and report["card"] and report["rings"]
        assert report["born"] == 0
        assert report["drawing"] == 0
        assert report["breathers"] >= 1
        assert report["breathing"], "a ring's breathing was restarted"
        assert report["jump"] < MAX_RATE
    finally:
        context.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_the_first_three_seconds_neither_shift_the_layout_nor_change_the_theme(
    browser, base_url, width
):
    context = make_context(
        browser, base_url, width=width, motion="no-preference", scripts=[PIN_DAY, WATCH]
    )
    try:
        page = context.new_page()
        answers = {"data": SNAPSHOT}
        serve_live(page, answers)
        open_front_page(page, base_url)
        settled(page)
        # Three seconds of the page's life, whatever the machine's speed.
        page.wait_for_function("() => performance.now() >= 3000", timeout=15000)
        page.evaluate("() => { __watch.take_cls(); }")
        report = page.evaluate(
            "() => ({ cls: __watch.cls, seen: __watch.clsSeen, themes: __watch.themes,"
            " paintAt: __watch.paintAt, jump: __watch.jump, moved: __watch.moved })"
        )
        assert report["seen"], "this browser does not report layout shifts"
        assert report["cls"] < CLS_LIMIT, report["cls"]
        # Any shift of the buttons, whatever its size: the phone list reserves its room.
        assert report["moved"] < MAX_MOVE, report["moved"]
        # The theme is set once, by the script in the head, and never changes again.
        assert [(t["from"], t["to"]) for t in report["themes"]] == [(None, "day")]
        if report["paintAt"] is not None:
            assert report["themes"][0]["at"] <= report["paintAt"]
        assert page.get_attribute("html", "data-theme") == "day"
        # The rings start at full opacity and move smoothly from there.
        assert report["jump"] < MAX_RATE
        assert page.evaluate("() => window.__csp") == []
    finally:
        context.close()
