// Tests for the shared release helpers and the Apple adapter's parser.
// node --test 'tests/*.test.mjs'    (node:test and node:assert only; nothing to install)

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { FAMILIES, VENDORS, familyIds } from '../deploy/families.js';
import {
  MAX_RELEASES_PER_SOURCE,
  applyNotes,
  isLine,
  markUnlabelledCandidates,
  mergeReleases,
  mergeReleasesChecked,
  parseDate,
  sortReleases,
  withLine,
} from '../deploy/releases.js';
import apple, { FEED_URL, canonicalId, parseFeed, parseTitle } from '../deploy/sources/apple.js';

const FEED = readFileSync(fileURLToPath(new URL('./fixtures/releases.rss', import.meta.url)), 'utf8');

const item = (title, pubDate, id = title) =>
  `<item><title>${title}</title><link>https://developer.apple.com/news/releases/?id=${id}</link>` +
  `<guid>https://developer.apple.com/news/releases/?id=${id}</guid><pubDate>${pubDate}</pubDate></item>`;
const rss = (...items) => `<?xml version="1.0"?><rss><channel>${items.join('')}</channel></rss>`;

describe('parseDate', () => {
  it('converts named and numeric zones to UTC', () => {
    assert.equal(parseDate('Mon, 05 Oct 2026 11:00:00 PDT'), '2026-10-05T18:00:00Z');
    assert.equal(parseDate('Tue, 08 Dec 2026 11:00:00 PST'), '2026-12-08T19:00:00Z');
    assert.equal(parseDate('Tue, 08 Dec 2026 11:00:00 GMT'), '2026-12-08T11:00:00Z');
    assert.equal(parseDate('Tue, 08 Dec 2026 11:00:00 UT'), '2026-12-08T11:00:00Z');
    assert.equal(parseDate('Tue, 08 Dec 2026 11:00:00 +0200'), '2026-12-08T09:00:00Z');
    assert.equal(parseDate('Tue, 08 Dec 2026 11:00:00 -0530'), '2026-12-08T16:30:00Z');
    assert.equal(parseDate('8 Dec 2026 23:30 PST'), '2026-12-09T07:30:00Z');
    assert.equal(parseDate('29 Feb 2028 10:00:00 GMT'), '2028-02-29T10:00:00Z');
    assert.equal(parseDate('31 Oct 2026 10:00:00 GMT'), '2026-10-31T10:00:00Z');
  });

  it('refuses what it cannot read', () => {
    for (const bad of [
      '',
      'yesterday',
      'Mon, 05 Foo 2026 11:00:00 PDT',
      '05 Oct 2026 11:00:00 XYZ',
      'Wed, 31 Sep 2026 10:00:00 PDT',
      'Mon, 00 Oct 2026 10:00:00 PDT',
      '30 Feb 2026 10:00:00 GMT',
      '29 Feb 2027 10:00:00 GMT',
    ]) {
      assert.equal(parseDate(bad), null, bad);
    }
  });
});

describe('release lines', () => {
  it('accepts a short token and nothing else', () => {
    for (const good of ['stable', 'long-term', 'testing', '24H2', '7.23', 'a']) {
      assert.equal(isLine(good), true, good);
    }
    for (const bad of ['', ' ', '-x', 'a b', 'x'.repeat(17), '<b>', 'a/b', 24, null, undefined, {}]) {
      assert.equal(isLine(bad), false, String(bad));
    }
  });

  it('adds line as the last field, or leaves the release alone', () => {
    const base = { id: 'a', version: '1' };
    assert.deepEqual(Object.keys(withLine(base, 'stable')), ['id', 'version', 'line']);
    assert.equal(withLine(base, 'stable').line, 'stable');
    assert.equal(withLine(base, 'bad value'), base);
    assert.equal('line' in withLine(base, null), false);
    assert.equal('line' in base, false);
  });
});

describe('the families config', () => {
  it('lists the families of every vendor, each with a colour accent', () => {
    assert.deepEqual(familyIds('apple'), ['iOS', 'iPadOS', 'macOS', 'watchOS', 'tvOS', 'visionOS']);
    assert.deepEqual(familyIds('mikrotik'), ['RouterOS']);
    assert.deepEqual(familyIds('google'), ['Android']);
    assert.deepEqual(familyIds('microsoft'), ['Windows']);
    assert.deepEqual(familyIds('valve'), ['SteamOS']);
    assert.deepEqual(familyIds('nobody'), []);
    for (const family of FAMILIES) {
      assert.match(family.accent, /^#[0-9a-f]{6}$/i, family.id);
      assert.match(family.accentText, /^#[0-9a-f]{6}$/i, family.id);
      assert.ok(family.vendor && family.name, family.id);
      assert.equal(family.headline, undefined, family.id);
    }
    assert.equal(new Set(FAMILIES.map((family) => family.id)).size, FAMILIES.length);
  });

  it('gives each family its accent and the darker text colour used on a light page', () => {
    assert.deepEqual(
      FAMILIES.map((family) => [family.id, family.accent, family.accentText]),
      [
        ['iOS', '#d7452f', '#c53b26'],
        ['iPadOS', '#a36f14', '#926312'],
        ['macOS', '#288b35', '#247c2f'],
        ['watchOS', '#158591', '#137883'],
        ['tvOS', '#7869d9', '#6a5ad5'],
        ['visionOS', '#cc3fa1', '#bd3293'],
        ['RouterOS', '#8a7566', '#7c695c'],
        ['Android', '#738003', '#677303'],
        ['Windows', '#1a80b6', '#1773a4'],
        ['SteamOS', '#b26070', '#a85163'],
      ],
    );
  });

  it('names each vendor and the page its data comes from', () => {
    assert.deepEqual(VENDORS.map((vendor) => vendor.id), ['apple', 'mikrotik', 'google', 'microsoft', 'valve']);
    for (const vendor of VENDORS) {
      assert.ok(vendor.name, vendor.id);
      assert.match(vendor.source.url, /^https:\/\//, vendor.id);
      assert.ok(vendor.source.name && vendor.source.hosts.length, vendor.id);
      assert.ok(FAMILIES.some((family) => family.vendor === vendor.id), vendor.id);
    }
    for (const family of FAMILIES) {
      assert.ok(VENDORS.some((vendor) => vendor.id === family.vendor), family.id);
    }
  });
});

describe('the Apple adapter', () => {
  it('has the adapter shape, with the feed as its only allowed URL', () => {
    assert.equal(apple.id, 'apple-developer-releases');
    assert.equal(apple.vendor, 'apple');
    assert.deepEqual(apple.urls, [FEED_URL]);
    assert.equal(FEED_URL, 'https://developer.apple.com/news/releases/rss/');
    assert.equal(apple.parse, parseFeed);
  });
});

describe('parseTitle', () => {
  it('reads release, beta and RC titles', () => {
    assert.deepEqual(parseTitle('iOS 27.2 beta 3 (24B5099f)'), {
      vendor: 'apple',
      family: 'iOS',
      version: '27.2',
      major: 27,
      stage: 'beta',
      beta: 3,
      build: '24B5099f',
    });
    assert.deepEqual(parseTitle('macOS 27.0.1 (26A434)'), {
      vendor: 'apple',
      family: 'macOS',
      version: '27.0.1',
      major: 27,
      stage: 'release',
      beta: null,
      build: '26A434',
    });
    assert.deepEqual(parseTitle('iOS 27.1 RC (24B90)'), {
      vendor: 'apple',
      family: 'iOS',
      version: '27.1',
      major: 27,
      stage: 'rc',
      beta: null,
      build: '24B90',
    });
    assert.deepEqual(parseTitle('visionOS 27.1 RC 2 (24N90)'), {
      vendor: 'apple',
      family: 'visionOS',
      version: '27.1',
      major: 27,
      stage: 'rc',
      beta: 2,
      build: '24N90',
    });
    assert.equal(parseTitle('iPadOS 27 beta (24A5001a)').beta, null);
  });

  it('skips everything that is not one of the six families', () => {
    for (const title of [
      'Xcode 27.1 RC (27A9275)',
      'App Store Connect 3.3',
      'AirPods beta (9A292e)',
      'TestFlight Update',
    ]) {
      assert.equal(parseTitle(title), null, title);
    }
  });
});

describe('parseFeed on the recorded feed', () => {
  const releases = parseFeed(FEED);
  const count = (family) => releases.filter((r) => r.family === family).length;

  it('keeps the six families and nothing else', () => {
    assert.equal(releases.length, 28);
    assert.deepEqual(
      ['iOS', 'iPadOS', 'macOS', 'watchOS', 'tvOS', 'visionOS'].map(count),
      [6, 9, 3, 4, 3, 3],
    );
  });

  it('is newest first with unique ids', () => {
    assert.equal(new Set(releases.map((r) => r.id)).size, releases.length);
    for (let i = 1; i < releases.length; i += 1) {
      assert.ok(releases[i - 1].date >= releases[i].date, `${i} is out of order`);
    }
  });

  it('parses stage, build and the UTC date of a beta', () => {
    const ios = releases.find((r) => r.family === 'iOS' && r.version === '27.2');
    assert.equal(ios.stage, 'beta');
    assert.equal(ios.beta, 3);
    assert.equal(ios.build, '24B5099f');
    assert.equal(ios.title, 'iOS 27.2 beta 3 (24B5099f)');
    assert.equal(ios.date, '2026-10-05T18:00:00Z'); // 11:00 PDT
    assert.equal(ios.url, 'https://developer.apple.com/news/releases/?id=10052026a');
    assert.equal(ios.id, ios.url);
  });

  it('parses final releases', () => {
    const mac = releases.find((r) => r.family === 'macOS' && r.version === '27.0.1');
    assert.equal(mac.stage, 'release');
    assert.equal(mac.beta, null);
    assert.equal(mac.build, '26A434');
    assert.equal(mac.major, 27);
    assert.equal(releases.find((r) => r.family === 'iOS' && r.version === '15.8.8').major, 15);
  });

  it('gives every release the whole multi-vendor contract', () => {
    const keys = [
      'beta', 'build', 'date', 'family', 'id', 'major', 'source', 'stage', 'title', 'url',
      'vendor', 'version',
    ];
    for (const r of releases) {
      assert.deepEqual(Object.keys(r).sort(), keys);
      assert.ok(!('line' in r), 'Apple has one line per family');
      assert.equal(r.vendor, 'apple');
      assert.equal(r.source, 'apple-developer-releases');
      assert.match(r.date, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
      assert.match(r.url, /^https:\/\/developer\.apple\.com\//);
      assert.ok(['release', 'beta', 'rc'].includes(r.stage));
      assert.ok(r.build.length > 0);
      assert.equal(typeof r.major, 'number');
    }
  });
});

describe('parseFeed edge cases', () => {
  it('reads RC titles, CDATA and entities, and uses PST in winter', () => {
    const feed = rss(
      item('iOS 27.1 RC 2 (24B90)', 'Tue, 08 Dec 2026 11:00:00 PST', 'a'),
      '<item><title><![CDATA[macOS 27.1 RC (26B90)]]></title><link>https://developer.apple.com/x?a=1&amp;b=2</link>' +
        '<pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate></item>',
    );
    const [ios, mac] = parseFeed(feed);
    assert.deepEqual([ios.stage, ios.beta, ios.date], ['rc', 2, '2026-12-08T19:00:00Z']);
    assert.deepEqual([mac.family, mac.stage, mac.beta], ['macOS', 'rc', null]);
    assert.equal(mac.url, 'https://developer.apple.com/x?a=1&b=2');
    assert.equal(mac.id, mac.url); // no guid: the link is the id
  });

  it('maps the release-YYYYMMDDx/ link form to the stable ?id=MMDDYYYYx id', () => {
    const base = 'https://developer.apple.com/news/releases/';
    const moved = (title, date, slug) =>
      `<item><title>${title}</title><link>${base}${slug}</link><guid>${base}${slug}</guid>` +
      `<pubDate>${date}</pubDate></item>`;
    const [tv] = parseFeed(rss(moved('tvOS 27.2.1 (24K157)', 'Mon, 07 Dec 2026 10:00:00 PST', 'release-20261207b/')));
    assert.equal(tv.id, `${base}?id=12072026b`);
    assert.equal(tv.url, `${base}release-20261207b/`);
    assert.equal(canonicalId(`${base}?id=12072026b`), `${base}?id=12072026b`);
    assert.equal(canonicalId(`${base}release-20261207/`), `${base}?id=12072026`);
    assert.equal(canonicalId('https://developer.apple.com/x?a=1'), 'https://developer.apple.com/x?a=1');
    assert.equal(canonicalId('https://evil.example/news/releases/release-20261207b/'),
      'https://evil.example/news/releases/release-20261207b/');
  });

  it('merges a release seen under both link forms into one row', () => {
    const base = 'https://developer.apple.com/news/releases/';
    const stored = parseFeed(rss(item('macOS 27.3 beta 2 (26C5047e)', 'Mon, 16 Nov 2026 10:00:00 PST', '11162026c')));
    const fresh = parseFeed(rss(
      `<item><title>macOS 27.3 beta 2 (26C5047e)</title><link>${base}release-20261116c/</link>` +
        `<guid>${base}release-20261116c/</guid><pubDate>Mon, 16 Nov 2026 10:00:00 PST</pubDate></item>`,
    ));
    const merged = mergeReleases(stored, fresh);
    assert.equal(merged.length, 1);
    assert.equal(merged[0].id, `${base}?id=11162026c`);
  });

  it('drops items with a bad date, a foreign link or a non-https link', () => {
    const bad = (link, date = 'Mon, 05 Oct 2026 11:00:00 PDT') =>
      `<item><title>iOS 27.2 (24B1)</title><link>${link}</link><pubDate>${date}</pubDate></item>`;
    assert.deepEqual(parseFeed(rss(bad('https://evil.example/x'))), []);
    assert.deepEqual(parseFeed(rss(bad('http://developer.apple.com/x'))), []);
    assert.deepEqual(parseFeed(rss(bad('https://developer.apple.com/x', 'soon'))), []);
    assert.equal(parseFeed(rss(bad('https://developer.apple.com/x'))).length, 1);
  });

  it('survives empty and malformed input', () => {
    for (const text of ['', 'not xml', '<rss><item><title>iOS 27.2</title></item></rss>', undefined]) {
      assert.deepEqual(parseFeed(text), []);
    }
  });

  it('keeps no release-notes text, only title, build, date and link', () => {
    const feed =
      '<rss><channel><item><title>iOS 27.2 (24B1)</title><link>https://developer.apple.com/x</link>' +
      '<pubDate>Mon, 05 Oct 2026 11:00:00 PDT</pubDate>' +
      '<description>Long release notes that must not be stored.</description></item></channel></rss>';
    const [release] = parseFeed(feed);
    assert.equal(JSON.stringify(release).includes('release notes'), false);
  });
});

describe('mergeReleases', () => {
  const r = (id, date, extra = {}) => ({ id, date, ...extra });

  it('unions by id, newest first, and lets the second list win', () => {
    const merged = mergeReleases(
      [r('a', '2026-01-01T00:00:00Z', { build: 'old' }), r('b', '2026-03-01T00:00:00Z')],
      [r('a', '2026-01-01T00:00:00Z', { build: 'new' }), r('c', '2026-02-01T00:00:00Z')],
    );
    assert.deepEqual(merged.map((x) => x.id), ['b', 'c', 'a']);
    assert.equal(merged[2].build, 'new');
  });

  const legacyAppleId = 'https://developer.apple.com/news/releases/?id=11132026a';
  const currentAppleId = 'https://developer.apple.com/news/releases/release-20261113a/';
  const appleRelease = (id, extra = {}) => r(id, '2026-11-13T18:00:00Z', {
    vendor: 'apple', source: 'apple-developer-releases', family: 'tvOS',
    version: '27.2.1', stage: 'release', beta: null, build: '24K157', url: id, ...extra,
  });

  it('folds Apple RSS permalink aliases with a stable id and the current link', () => {
    const previous = appleRelease(legacyAppleId, { summary: 'Source summary' });
    const current = appleRelease(currentAppleId);
    const expected = [{ ...current, id: legacyAppleId, summary: 'Source summary' }];
    assert.deepEqual(mergeReleases([previous], [current]), expected);
    assert.deepEqual(mergeReleases([current], [previous]), expected);
    assert.deepEqual(mergeReleases(expected, [current]), expected);
    assert.deepEqual(mergeReleases([], [current]), [current]);
    const legacyRss = `<rss>${item('tvOS 27.2.1 (24K157)', 'Fri, 13 Nov 2026 18:00 GMT', '11132026a')}</rss>`;
    const currentRss = legacyRss.replaceAll(legacyAppleId, currentAppleId);
    assert.equal(mergeReleases(parseFeed(legacyRss), parseFeed(currentRss)).length, 1);
  });

  it('keeps notes from either Apple permalink, giving the stable ID precedence', () => {
    const releases = mergeReleases([appleRelease(legacyAppleId)], [appleRelease(currentAppleId)]);
    const withNotes = (notes) => applyNotes(releases, { schema: 1, notes })[0].summary;
    assert.equal(withNotes({ [legacyAppleId]: 'Original note' }), 'Original note');
    assert.equal(withNotes({ [currentAppleId]: 'New link note' }), 'New link note');
    assert.equal(withNotes({
      [legacyAppleId]: 'Original note', [currentAppleId]: 'New link note',
    }), 'Original note');
  });

  it('does not fold different builds, stages, families, dates, sources or Apple release IDs', () => {
    const previous = appleRelease(legacyAppleId);
    for (const extra of [
      { build: '24K158' }, { version: '27.2.2' }, { stage: 'rc' }, { beta: 2 },
      { family: 'iOS' }, { date: '2026-11-14T18:00:00Z' }, { source: 'other' },
      { vendor: 'other' }, { url: 'https://example.com/' },
    ]) {
      assert.equal(mergeReleases([previous], [appleRelease(currentAppleId, extra)]).length, 2);
    }
    const sibling = appleRelease(currentAppleId.replace('13a/', '13b/'));
    assert.equal(mergeReleases([previous], [sibling]).length, 2);
  });

  const at = (i) => new Date(Date.UTC(2026, 0, 1) + i * 60000).toISOString();
  const many = (source, n, offset = 0) =>
    Array.from({ length: n }, (_, i) => r(`${source}-${i}`, at(offset + i), { source }));

  it('caps each source at its newest rows and tolerates junk', () => {
    const merged = mergeReleases(
      many('big', MAX_RELEASES_PER_SOURCE + 100),
      [null, { date: 'x' }, r('', 'y')],
    );
    assert.equal(merged.length, MAX_RELEASES_PER_SOURCE);
    assert.equal(merged[0].id, `big-${MAX_RELEASES_PER_SOURCE + 99}`);
    assert.equal(merged.at(-1).id, 'big-100');
    assert.deepEqual(mergeReleases(undefined, null), []);
  });

  it('caps per source: one big source cannot evict another', () => {
    // The big source is newer than every small row, so a global cap would drop the small ones.
    const small = many('small', 5);
    const big = many('big', MAX_RELEASES_PER_SOURCE + 50, 1000);
    const { releases, dropped } = mergeReleasesChecked(small, big);
    assert.equal(releases.filter((x) => x.source === 'small').length, 5);
    assert.equal(releases.filter((x) => x.source === 'big').length, MAX_RELEASES_PER_SOURCE);
    assert.deepEqual(dropped, { big: 50 });
  });

  it('sortReleases orders and dedupes but never caps', () => {
    const list = many('x', MAX_RELEASES_PER_SOURCE + 20);
    const sorted = sortReleases([...list, list[0]]);
    assert.equal(sorted.length, MAX_RELEASES_PER_SOURCE + 20);
    assert.equal(sorted[0].id, `x-${MAX_RELEASES_PER_SOURCE + 19}`);
    assert.equal(mergeReleasesChecked([], sorted).dropped.x, 20);
  });

  const apple = (id, date, extra = {}) =>
    r(id, date, {
      source: 'apple-developer-releases', vendor: 'apple', family: 'iPadOS', version: '26.7.4',
      stage: 'release', beta: null, build: '23H226', ...extra,
    });

  it('marks an Apple release posted again with the same build as its RC', () => {
    // Apple posted iPadOS 26.7.4 (23H226) on 7 December 2026 as the RC, with no "RC" in the
    // title, and again on 14 December as the release.
    const rc = apple('?id=12072026a', '2026-12-07T18:00:00Z');
    const final = apple('?id=12142026a', '2026-12-14T18:00:00Z');
    for (const merged of [mergeReleases([rc], [final]), mergeReleases([final, rc], []), sortReleases([rc, final])]) {
      assert.deepEqual(merged.map((x) => [x.id, x.stage, x.beta]), [
        ['?id=12142026a', 'release', null],
        ['?id=12072026a', 'rc', null],
      ]);
    }
    // Until the release is posted, the RC is all there is, and it reads as a release.
    assert.equal(mergeReleases([rc], [])[0].stage, 'release');
  });

  it('leaves other repeats alone', () => {
    const final = apple('b', '2026-12-14T18:00:00Z');
    const cases = [
      // Same day: not an RC and its release, so nothing is guessed.
      [apple('a', '2026-12-14T18:00:00Z'), final],
      // Another build, version or family.
      [apple('a', '2026-12-07T18:00:00Z', { build: '23H225' }), final],
      [apple('a', '2026-12-07T18:00:00Z', { version: '26.7.3' }), final],
      [apple('a', '2026-12-07T18:00:00Z', { family: 'iOS' }), final],
      // Already a beta or an RC.
      [apple('a', '2026-12-07T18:00:00Z', { stage: 'rc', beta: 2 }), final],
      // Another source, or no build.
      [apple('a', '2026-12-07T18:00:00Z', { source: 'other' }), final],
      [apple('a', '2026-12-07T18:00:00Z', { build: '' }), apple('b', '2026-12-14T18:00:00Z', { build: '' })],
    ];
    for (const list of cases) {
      const before = [...list].sort((x, y) => (x.date < y.date ? 1 : -1));
      assert.deepEqual(markUnlabelledCandidates(before), before);
    }
  });

  it('reports nothing dropped when every source fits', () => {
    const { releases, dropped } = mergeReleasesChecked(
      many('a', MAX_RELEASES_PER_SOURCE),
      many('b', MAX_RELEASES_PER_SOURCE),
    );
    assert.equal(releases.length, 2 * MAX_RELEASES_PER_SOURCE);
    assert.deepEqual(dropped, {});
  });
});
