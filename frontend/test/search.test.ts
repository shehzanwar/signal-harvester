import assert from "node:assert/strict";
import { test } from "node:test";
import { nearMatches, olderMegabytes, olderSearch, parseQuery, searchStories, type SearchOrder } from "../src/lib/search.ts";
import type { Article } from "../src/types.ts";

function story(id: string, title: string, more: Partial<Article> = {}): Article {
  return {
    id, title, feed_name: "BBC News", url: `https://example.org/${id}`, tier: "T3", tags: [],
    fetched_at: "2026-12-20T13:00:00Z", published_at: "2026-12-20T10:00:00Z",
    sentiment_label: "neutral", sentiment_score: 0, ...more,
  };
}

const find = (items: Article[], text: string, order: SearchOrder = "best") =>
  searchStories(items, parseQuery(text), order).map((a) => a.id);

const lawsuit = story("lawsuit", "Publisher files lawsuit against OpenAI");
const chips = story("chips", "Nvidia resumes chip sales", { enrich_summary: "China approved the newest chips." });

test("every word counts, in any order", () => {
  assert.deepEqual(find([lawsuit, chips], "openai lawsuit"), ["lawsuit"]);
  assert.deepEqual(find([lawsuit, chips], "nvidia chips china"), ["chips"]);
  assert.deepEqual(find([lawsuit, chips], "china nvidia"), ["chips"]);
});

test("a missing word drops the story", () => {
  assert.deepEqual(find([lawsuit, chips], "openai lawsuit china"), []);
});

test("a word's beginning finds it, at half the weight", () => {
  const max = story("max", "Verstappen wins again");
  assert.deepEqual(find([max], "verst"), ["max"]);
  assert.deepEqual(find([max], "stappen"), []);
  const whole = story("whole", "A fed decision", { published_at: "2026-12-01T00:00:00Z" });
  const longer = story("longer", "Federal decision");
  assert.deepEqual(find([longer, whole], "fed"), ["whole", "longer"]);
});

test("one or two letters must match a whole word: ai is not said", () => {
  const said = story("said", "Aides said nothing", { enrich_summary: "He said it again." });
  const ai = story("ai", "An AI-written report");
  assert.deepEqual(find([said, ai], "ai"), ["ai"]);
  assert.deepEqual(find([said, ai], "sa"), []);
});

test("accents and possessives don't matter", () => {
  const goal = story("goal", "Mbappé's double");
  assert.deepEqual(find([goal], "mbappe"), ["goal"]);
  assert.deepEqual(find([goal], "MBAPPÉ"), ["goal"]);
});

test("simple plurals don't matter, either way round", () => {
  const many = story("many", "Lakers report two injuries");
  const one = story("one", "Lakers injury update");
  assert.deepEqual(find([many, one], "laker injury").sort(), ["many", "one"]);
  assert.deepEqual(find([many, one], "lakers injuries").sort(), ["many", "one"]);
  assert.deepEqual(find([story("m", "Two boxes and a match")], "box matches"), ["m"]);
  assert.deepEqual(find([story("g", "Board games night")], "game"), ["g"]);
  // "news" is not the plural of "new".
  assert.deepEqual(find([story("n", "A new ruling", { feed_name: "Axios" })], "news"), []);
});

test("quotes search for the exact phrase, as whole words", () => {
  const cut = story("cut", "Fed signals an interest rate cut");
  const spread = story("spread", "Rate of interest: a cut above");
  assert.deepEqual(find([cut, spread], '"interest rate cut"'), ["cut"]);
  assert.deepEqual(find([cut, spread], "“interest rate cut”"), ["cut"]); // a phone's quotes
  assert.deepEqual(find([cut], '"interest rate cu"'), []);
  assert.deepEqual(find([cut, spread], '"rate cut" fed'), ["cut"]);
  assert.deepEqual(find([cut], '"rate cut" china'), []);
});

test("an unclosed quote is still being typed", () => {
  const cut = story("cut", "Fed signals an interest rate cut");
  assert.deepEqual(find([cut], '"interest ra'), ["cut"]);
  assert.deepEqual(find([cut], '"rate interest'), []);
  assert.equal(parseQuery('"'), null);
});

test("outlet names and tags are searched", () => {
  const tagged = story("tag", "A quiet day", { tags: ["interest_rates"], feed_name: "The Verge" });
  assert.deepEqual(find([tagged], "verge"), ["tag"]);
  assert.deepEqual(find([tagged], "interest rate"), ["tag"]);
});

test("nothing to search for: symbols only, one letter, or nothing", () => {
  for (const text of ["", "   ", "?!—", '""', "a"]) assert.equal(parseQuery(text), null, text);
  assert.deepEqual(find([lawsuit], "&&"), []);
  // One letter beside another word is fine.
  assert.deepEqual(find([story("c", "Vitamin C study")], "vitamin c"), ["c"]);
});

test("one row per event: the best match stands for it", () => {
  const items = [
    story("weak", "Markets today", { cluster_id: "c1", enrich_summary: "The fed rates decision." }),
    story("strong", "Fed rates held", { cluster_id: "c1" }),
    story("other", "Fed rates outlook"),
  ];
  assert.deepEqual(find(items, "fed rates").sort(), ["other", "strong"]);
});

test("best match first: headline, then tag, then summary", () => {
  const items = [
    story("summary", "One", { enrich_summary: "About tariffs." }),
    story("tag", "Two", { tags: ["tariffs"] }),
    story("title", "Tariffs rise"),
  ];
  assert.deepEqual(find(items, "tariffs"), ["title", "tag", "summary"]);
});

test("the exact phrase in a headline counts for more", () => {
  const items = [story("apart", "Rates and the fed"), story("together", "Fed rates")];
  assert.deepEqual(find(items, "fed rates"), ["together", "apart"]);
});

test("newer and more important stories get a small lift", () => {
  const old = story("old", "Tariffs", { published_at: "2026-09-01T00:00:00Z" });
  const fresh = story("new", "Tariffs");
  const big = story("big", "Tariffs", { tier: "T1", published_at: "2026-09-01T00:00:00Z" });
  assert.deepEqual(find([old, fresh], "tariffs"), ["new", "old"]);
  assert.deepEqual(find([old, big], "tariffs"), ["big", "old"]);
});

test("the two orders", () => {
  const items = [
    story("older-headline", "Tariffs rise", { published_at: "2026-12-01T00:00:00Z" }),
    story("newer-summary", "Trade", { enrich_summary: "Tariffs again." }),
  ];
  assert.deepEqual(find(items, "tariffs", "best"), ["older-headline", "newer-summary"]);
  assert.deepEqual(find(items, "tariffs", "newest"), ["newer-summary", "older-headline"]);
});

test("results the PC matched are ordered, never dropped", () => {
  const items = [story("body", "Only in the article text"), story("title", "Tariffs rise")];
  assert.deepEqual(searchStories(items, parseQuery("tariffs"), "best", true).map((a) => a.id), ["title", "body"]);
});

test("older stories: tapped stays on, else only when the week has nothing", () => {
  const state = { searching: true, weekLoaded: true, weekMatches: 4 };
  assert.equal(olderSearch("off", state), "off");
  assert.equal(olderSearch("off", { ...state, weekMatches: 0 }), "auto");
  assert.equal(olderSearch("auto", state), "off");
  assert.equal(olderSearch("on", state), "on");
  assert.equal(olderSearch("on", { ...state, searching: false }), "on");
  // Before the week has arrived nothing is known to be missing.
  assert.equal(olderSearch("off", { ...state, weekLoaded: false, weekMatches: 0 }), "off");
  assert.equal(olderSearch("off", { ...state, searching: false, weekMatches: 0 }), "off");
});

test("the size on the button", () => {
  assert.equal(olderMegabytes(12_839), 3);
  assert.equal(olderMegabytes(0), 1);
});

test("dotted initials are one word, the same as without dots", () => {
  const items = [story("dotted", "U.S. strikes kill five"), story("plain", "US strikes resume")];
  assert.deepEqual(find(items, "US strikes").sort(), ["dotted", "plain"]);
  assert.deepEqual(find(items, "U.S. strikes"), find(items, "US strikes"));
  assert.deepEqual(find(items, "u.s strikes"), find(items, "US strikes"));
  assert.deepEqual(find(items, '"U.S. strikes"').sort(), ["dotted", "plain"]);
  assert.deepEqual(find(items, '"US strikes"').sort(), ["dotted", "plain"]);
});

test("a sentence ending in initials still splits from the next", () => {
  for (const title of ["Held in the U.S. The bill passed", "Held in the U.S.The bill passed"]) {
    const items = [story("s", title)];
    assert.deepEqual(find(items, '"in the US the bill"'), ["s"], title);
    assert.deepEqual(find(items, "U.S. bill"), ["s"], title);
  }
});

test("names written with initials work both ways", () => {
  const items = [story("dotted", "J.D. Vance speaks"), story("plain", "JD Vance travels")];
  assert.deepEqual(find(items, "JD Vance").sort(), ["dotted", "plain"]);
  assert.deepEqual(find(items, "J.D. Vance"), find(items, "JD Vance"));
});

test("a web address is not initials", () => {
  assert.deepEqual(find([story("w", "Posted on x.com today")], "com"), ["w"]);
});

// Stories with only some of the words.
const near = (items: Article[], text: string, order: SearchOrder = "best") => {
  const query = parseQuery(text);
  return nearMatches(items, query, order, searchStories(items, query, order)).map((a) => a.id);
};

/** Stories that say "club" and nothing else of note, so that word is common. */
const filler = Array.from({ length: 8 }, (_, i) => story(`club${i}`, `Club news ${i}`));

test("a question finds stories with some of its words", () => {
  const sacked = story("sacked", "Rovers sack manager Dana Quill");
  const garden = story("garden", "Who did the best gardens?");
  assert.deepEqual(find([sacked, garden], "Who replaced Dana Quill as manager?"), []);
  // "who" and "as" alone say nothing about a story.
  assert.deepEqual(near([sacked, garden], "Who replaced Dana Quill as manager?"), ["sacked"]);
  assert.deepEqual(near([sacked, garden], "who did the"), []);
  // With the filler gone, one word can be enough.
  assert.deepEqual(find([sacked, garden], "who is Quill"), []);
  assert.deepEqual(near([sacked, garden], "who is Quill"), ["sacked"]);
});

test("a rare word counts for more than common ones", () => {
  const rare = story("rare", "Zephyr deal signed", { published_at: "2026-11-01T00:00:00Z" });
  const common = story("common", "Club statement on the club season");
  assert.equal(near([...filler, common, rare], "zephyr club offer")[0], "rare");
});

test("full matches come first and are not repeated", () => {
  const both = story("both", "Zephyr club deal");
  const one = story("one", "Zephyr deal");
  const same = story("same", "Zephyr", { cluster_id: "c" });
  const whole = story("whole", "Zephyr club", { cluster_id: "c" });
  assert.deepEqual(find([both, one], "zephyr club"), ["both"]);
  assert.deepEqual(near([both, one], "zephyr club"), ["one"]);
  // One row per event across the two lists.
  assert.deepEqual(near([same, whole, one], "zephyr club"), ["one"]);
});

test("enough full matches, or one word, and there is no second list", () => {
  const many = Array.from({ length: 5 }, (_, i) => story(`m${i}`, "Zephyr club"));
  assert.deepEqual(near([...many, story("one", "Zephyr deal")], "zephyr club"), []);
  assert.deepEqual(near([...many.slice(1), story("one", "Zephyr deal")], "zephyr club"), ["one"]);
  assert.deepEqual(near([story("v", "Verstappen wins")], "stappen"), []);
  assert.deepEqual(near([story("v", "Verstappen wins")], ""), []);
});

test("quoted phrases stay strict", () => {
  const cut = story("cut", "Fed signals an interest rate cut");
  const rate = story("rate", "Rate of interest: a cut above the Fed");
  assert.deepEqual(near([cut, rate], '"interest rate cut" zephyr fed'), ["cut"]);
  assert.deepEqual(near([cut, rate], '"interest rate cut"'), []);
  assert.deepEqual(near([rate], '"interest rate cut" fed'), []);
});

test("the second list is short, and newest reorders only what was chosen", () => {
  const items = Array.from({ length: 30 }, (_, i) =>
    story(`s${String(i).padStart(2, "0")}`, "Zephyr", { published_at: `2026-11-${String(i + 1).padStart(2, "0")}T00:00:00Z` }));
  const older = story("best", "Zephyr deal", { published_at: "2026-09-01T00:00:00Z" });
  const chosen = near([...items, older], "zephyr deal offer");
  assert.equal(chosen.length, 20);
  assert.equal(chosen[0], "best");
  const newest = near([...items, older], "zephyr deal offer", "newest");
  assert.deepEqual([...newest].sort(), [...chosen].sort());
  assert.equal(newest.at(-1), "best");
});
