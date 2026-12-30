import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import PaperPage, { metadata } from "../app/paper/page";
import {
  PAPER_AUTHORS,
  PAPER_REPO_URL,
  PAPER_REVISION,
  PAPER_REVISION_DATE,
  PAPER_TITLE,
  PAPER_VERSION,
  calculatorUrl,
  paperHtmlUrl,
  paperPageUrl,
  paperPdfUrl,
} from "../src/paperVersion";

const RENDER_DIR = "public/paper/web";
// Assembled at runtime so the guard below can scan this file too, rather than
// tripping over its own assertion.
const EXTERNAL_DEPLOYMENT = ["spm-threshold-paper", "vercel", "app"].join(".");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const renderedLinks = () =>
  within(screen.getByTestId("paper-actions")).getAllByRole("link");

const allLinks = () => Array.from(document.querySelectorAll("a"));

const descriptions = () => [
  metadata.description,
  metadata.openGraph.description,
  metadata.twitter.description,
];

const normalize = (text) =>
  text
    .replaceAll("\u2019", "'")
    .replaceAll("\u2212", "-")
    .replace(/\s+/g, " ")
    .trim();

const sentences = (text) => normalize(text).split(/(?<=[.?!])\s+(?=[A-Z(])/);

const MAIN_RESULT =
  "Across all 21 tenure-years, our thresholds range from 2.14 percent below BLS's published thresholds to 1.44 percent above them, with a mean absolute deviation of 0.80 percent.";
const OUT_OF_POCKET_RESULT =
  "With out-of-pocket spending alone, they fall short of BLS's by 4.17 to 7.28 percent.";
const DESCRIPTION_RESULT =
  "Across 21 tenure-years, our thresholds range from 2.14 percent below the published thresholds to 1.44 percent above them, with a mean absolute deviation of 0.80 percent.";

// The sentences of the lead and of each description, in order and word for
// word. Any change to a field's wording or order fails until someone updates
// its list here and checks the new sentence against the manuscript.
const LEAD_SENTENCES = [
  "From public Consumer Expenditure (CE) Interview files, we rebuild the Supplemental Poverty Measure thresholds that the Bureau of Labor Statistics (BLS) published for 2019 through 2025.",
  "We apply BLS's written food, shelter and utilities definitions to the CE's item-level expenditure records.",
  "We take clothing from the CE's apparel summary, which omits some items BLS's 2021 definitions paper counts as apparel.",
  "Following BLS's methods page, we add home internet and impute the five in-kind benefits BLS adds to spending.",
  MAIN_RESULT,
  OUT_OF_POCKET_RESULT,
  "In the paper, we separate what BLS documents from our readings of its documents and our assumptions, and we rerun the thresholds under alternatives to many of those choices.",
  "Earlier revisions of this paper also compared rules for projecting thresholds.",
  "That work now forms a separate paper, in progress.",
  `The manuscript below shows the paper at commit ${PAPER_REVISION}.`,
];
const DESCRIPTION_SENTENCES = [
  "How we rebuild the Bureau of Labor Statistics' 2019\u20132025 Supplemental Poverty Measure thresholds from public Consumer Expenditure microdata.",
  DESCRIPTION_RESULT,
];

// Each sentence that states a result, paired with the manuscript sentence
// that states the same result.
const SUPPORTED_CLAIMS = new Map([
  [MAIN_RESULT, MAIN_RESULT],
  [
    OUT_OF_POCKET_RESULT,
    "With out-of-pocket spending alone, our thresholds fall short of BLS's by 4.17 to 7.28 percent.",
  ],
  [DESCRIPTION_RESULT, MAIN_RESULT],
]);

// Every other listed sentence describes the paper and states no result.
const DESCRIPTIVE_SENTENCES = new Set(
  [...LEAD_SENTENCES, ...DESCRIPTION_SENTENCES].filter(
    (sentence) => !SUPPORTED_CLAIMS.has(sentence),
  ),
);

// A sentence states a result when it gives a decimal, a dollar amount, or a
// number with a percent or points unit.
const RESULT =
  /\d\.\d|\$\s?\.?\d|\d\s*(?:%|percent\b|percentage points?\b|points?\b)/;
const statesResult = (sentence) =>
  RESULT.test(sentence.replaceAll(PAPER_REVISION, ""));

// The only numbers a descriptive sentence may give: the years and the count
// of benefits the manuscript states, and the revision. Any other digit or
// count word in a descriptive sentence is a figure the pairs don't check.
// Keep these approvals independent of edits to the expected sentence lists.
const APPROVED_NUMERIC_SENTENCES = new Set([
  "From public Consumer Expenditure (CE) Interview files, we rebuild the Supplemental Poverty Measure thresholds that the Bureau of Labor Statistics (BLS) published for 2019 through 2025.",
  "We take clothing from the CE's apparel summary, which omits some items BLS's 2021 definitions paper counts as apparel.",
  "Following BLS's methods page, we add home internet and impute the five in-kind benefits BLS adds to spending.",
  `The manuscript below shows the paper at commit ${PAPER_REVISION}.`,
  "How we rebuild the Bureau of Labor Statistics' 2019\u20132025 Supplemental Poverty Measure thresholds from public Consumer Expenditure microdata.",
]);
const NUMBER_WORDS =
  /\d+|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|dozen|hundred|thousand|million|billion|trillion|twice|thrice)\b/gi;
const unapprovedNumbers = (sentence) =>
  APPROVED_NUMERIC_SENTENCES.has(sentence) ? [] : sentence.match(NUMBER_WORDS) ?? [];

// The sentences of the given texts that neither table lists.
const unlisted = (texts) =>
  texts
    .flatMap(sentences)
    .filter(
      (sentence) =>
        !SUPPORTED_CLAIMS.has(sentence) && !DESCRIPTIVE_SENTENCES.has(sentence),
    );

const renderHtml = () => readFileSync(join(RENDER_DIR, "index.html"), "utf8");

// The prose of an HTML page, one block per paragraph outside tables and
// navigation, so no sentence runs across a table or into a heading.
const paragraphsOf = (html) =>
  Array.from(
    new DOMParser().parseFromString(html, "text/html").querySelectorAll("p"),
  )
    .filter((paragraph) => !paragraph.closest("table, nav"))
    .map((paragraph) => normalize(paragraph.textContent));

const manuscriptParagraphs = () => paragraphsOf(renderHtml());

const NUMBER = /-?(?:\d[\d,]*(?:\.\d+)?|\.\d+)/g;
const UNIT = /\b(?:percentage points?|percent|points?)\b|%/g;
const DIRECTION =
  /\b(?:below|above|short|exceed\w*|trail\w*|rise|rises|rose|fall|falls|fell|higher|lower|more|less)\b/g;
const all = (pattern, text) => text.match(pattern) ?? [];

// True when the words occur within the other list in the same order.
const inOrder = (words, within) => {
  let next = 0;
  for (const word of within) if (word === words[next]) next += 1;
  return next === words.length;
};

// Why a claim and its manuscript sentence do not state the same result, if
// they do not: the sentence must be one of the manuscript's prose sentences,
// and the two must give the same numbers with their signs, in order, the
// same units, and the claim's direction words in the same order.
const pairProblems = (claim, source, paragraphs) => {
  const problems = [];
  if (!paragraphs.some((paragraph) => sentences(paragraph).includes(source)))
    problems.push("no prose sentence in the manuscript reads this way");
  if (all(NUMBER, claim).length === 0) problems.push("the claim has no number");
  for (const [name, pattern] of [
    ["numbers", NUMBER],
    ["units", UNIT],
  ])
    if (all(pattern, claim).join("|") !== all(pattern, source).join("|"))
      problems.push(`the ${name} differ`);
  if (!inOrder(all(DIRECTION, claim), all(DIRECTION, source)))
    problems.push("the direction words differ");
  return problems;
};

describe("paper version constant", () => {
  it("is a single seven-hex-digit revision and date, shared by every reference", () => {
    expect(PAPER_VERSION).toMatch(/^[0-9a-f]{7}-\d{8}$/);
    expect(PAPER_REVISION).toBe("72ec9e9");
    expect(PAPER_REVISION_DATE).toBe("2026-12-17");
    expect(PAPER_VERSION).toBe(
      `${PAPER_REVISION}-${PAPER_REVISION_DATE.replaceAll("-", "")}`,
    );
  });

  it("builds base-path-absolute URLs rather than page-relative ones", () => {
    for (const url of [paperHtmlUrl, paperPdfUrl, calculatorUrl, paperPageUrl])
      expect(url.startsWith(`${basePath}/`)).toBe(true);
    expect(paperHtmlUrl).toBe(
      `${basePath}/paper/web/index.html?v=${PAPER_VERSION}`,
    );
    expect(paperPdfUrl).toBe(
      `${basePath}/paper/web/index.pdf?v=${PAPER_VERSION}`,
    );
    expect(calculatorUrl).toBe(`${basePath}/`);
    expect(paperPageUrl).toBe(`${basePath}/paper/`);
  });
});

describe("paper wrapper page", () => {
  it("leads with the kicker, the manuscript title and the revision pill", () => {
    render(<PaperPage />);
    expect(screen.getByText("Working paper")).toBeVisible();
    expect(
      screen.getByRole("heading", { level: 1, name: PAPER_TITLE }),
    ).toBeVisible();
    expect(screen.getByTestId("paper-revision-pill")).toHaveTextContent(
      `Revision ${PAPER_REVISION} · ${PAPER_REVISION_DATE} · ${PAPER_AUTHORS}`,
    );
  });

  it("states the paper's results and the embedded snapshot", () => {
    render(<PaperPage />);
    const lead = screen.getByRole("heading", { level: 1 }).nextElementSibling;
    for (const claim of [
      "2019 through 2025",
      "21 tenure-years",
      "2.14 percent below",
      "1.44 percent above",
      "mean absolute deviation of 0.80 percent",
      "4.17 to 7.28 percent",
      PAPER_REVISION,
    ])
      expect(lead).toHaveTextContent(claim);
  });

  it("drops the projection and nowcast figures earlier revisions reported", () => {
    render(<PaperPage />);
    const lead = screen.getByRole("heading", { level: 1 }).nextElementSibling;
    for (const text of [lead.textContent, ...descriptions()])
      for (const stale of [
        "2.29 percent",
        "0.51 percent",
        "1.17 percent",
        "2.58 percent",
        "2.27 percent",
        "2.18 to 7.07",
        "0.75 to 3.63",
        "within 2.8",
        "nowcast",
        "projection rules",
      ])
        checkStale(text, stale);
  });

  it("gives the lead and each description exactly their listed sentences, in order", () => {
    render(<PaperPage />);
    const lead = screen.getByRole("heading", { level: 1 }).nextElementSibling;
    checkLead(lead);
    expect(descriptions()).toHaveLength(3);
    for (const description of descriptions())
      expect(sentences(description)).toEqual(DESCRIPTION_SENTENCES);
    checkClaims(SUPPORTED_CLAIMS);
    for (const sentence of DESCRIPTIVE_SENTENCES) {
      expect(statesResult(sentence), sentence).toBe(false);
      expect(unapprovedNumbers(sentence), sentence).toEqual([]);
    }
  });

  it("fails a description whose listed sentences are dropped, moved or repeated", () => {
    const [summary, result] = DESCRIPTION_SENTENCES;
    for (const edited of [
      summary,
      `${summary} That work now forms a separate paper, in progress. ${result}`,
      `${summary} ${OUT_OF_POCKET_RESULT} ${result}`,
      `${summary} ${result} ${result}`,
    ])
      expect(sentences(edited), edited).not.toEqual(DESCRIPTION_SENTENCES);
  });

  it("flags a figure in a sentence listed as descriptive", () => {
    for (const [sentence, numbers] of [
      ["Our thresholds exceed BLS's in 20 of the 21 cells.", ["20", "21"]],
      ["We rebuild them in 2020 dollars.", ["2020"]],
      ["We impute the six in-kind benefits.", ["six"]],
      ["Each costs $.50 more.", ["50"]],
    ])
      expect(unapprovedNumbers(sentence), sentence).toEqual(numbers);
    expect(statesResult("Each costs $.50 more.")).toBe(true);
  });

  it("pairs each result with the manuscript sentence behind it", () => {
    const paragraphs = manuscriptParagraphs();
    for (const [claim, source] of SUPPORTED_CLAIMS)
      expect(pairProblems(claim, source, paragraphs), claim).toEqual([]);
  });

  it("fails any reworded or added sentence", () => {
    render(<PaperPage />);
    const lead = normalize(
      screen.getByRole("heading", { level: 1 }).nextElementSibling.textContent,
    );
    for (const [from, to] of [
      ["2.14 percent below", "2.14 percent above"],
      ["fall short of", "exceeded"],
      ["4.17 to 7.28 percent", "4.17 to 7.28 percentage points"],
      ["4.17 to 7.28 percent", "4.17 percent to 7.28 percent"],
      ["0.80 percent", "-0.80 percent"],
      ["0.80 percent", "2020.2025 percent"],
      ["2.14 percent", "9,999.99 percent"],
      ["five in-kind benefits", "six in-kind benefits"],
      ["2019 through 2025", "2019 through 2026"],
    ]) {
      expect(lead.includes(from), from).toBe(true);
      expect(unlisted([lead.replace(from, to)]), to).not.toEqual([]);
    }
    const added = "In 2025, our renter threshold exceeded BLS's by $2020.";
    expect(unlisted([`${lead} ${added}`])).toEqual([added]);
    for (const result of [
      added,
      "Our thresholds differed by 2020.2025 percent.",
      "Our thresholds land within 3 percent of BLS's.",
    ])
      expect(statesResult(result), result).toBe(true);
  });

  it("rejects a pair whose sentences differ in figure, sign, unit or direction", () => {
    const paragraphs = manuscriptParagraphs();
    const [range, outOfPocket] = SUPPORTED_CLAIMS.values();
    expect(
      pairProblems(
        range.replace("0.80 percent", "-0.80 percent"),
        range,
        paragraphs,
      ),
    ).toEqual(["the numbers differ"]);
    for (const [claim, source] of [
      [
        "With out-of-pocket spending alone, they exceeded BLS's by 4.17 to 7.28 percent.",
        outOfPocket,
      ],
      [
        "With out-of-pocket spending alone, they fall short of BLS's by 4.17 to 7.28 percentage points.",
        outOfPocket,
      ],
      [
        "With out-of-pocket spending alone, they fall short of BLS's by 4.18 to 7.28 percent.",
        outOfPocket,
      ],
      ["Our thresholds differ by 9,999.99 percent.", range],
      [
        "Across all 21 tenure-years, our thresholds range from 2.14 percent above BLS's published thresholds to 1.44 percent below them, with a mean absolute deviation of 0.80 percent.",
        range,
      ],
      [
        "With out-of-pocket spending alone, they fall short of BLS's by 0.65 to 7.28 percent.",
        "With out-of-pocket spending alone, our thresholds fall short of BLS's by 0.65 to 7.28 percent.",
      ],
      [
        "Our thresholds range from 2.14 percent below BLS's.",
        "Our thresholds range from 2.14 percent below BLS's.",
      ],
    ])
      expect(pairProblems(claim, source, paragraphs), claim).not.toEqual([]);
  });

  it("reads the manuscript's prose without its tables or navigation", () => {
    expect(
      paragraphsOf(
        "<main><p>Outside.</p><table><tr><td><p>In a table.</p></td></tr></table><nav><p>In navigation.</p></nav></main>",
      ),
    ).toEqual(["Outside."]);
    const paragraphs = manuscriptParagraphs();
    expect(paragraphs.length).toBeGreaterThan(40);
    for (const source of new Set(SUPPORTED_CLAIMS.values()))
      expect(
        paragraphs.filter((paragraph) => sentences(paragraph).includes(source)),
        source,
      ).not.toHaveLength(0);
    // The sample-steps table holds this cell; no prose paragraph does. The
    // string is assembled here so that the stale-value guard, which bans its
    // bare form in every tracked file, can still scan this one.
    const cell = "-1." + "35% to -0.20%";
    expect(renderHtml().includes(cell)).toBe(true);
    expect(paragraphs.some((paragraph) => paragraph.includes(cell))).toBe(
      false,
    );
  });

  it("offers the four actions, each at its expected destination", () => {
    render(<PaperPage />);
    const links = renderedLinks();
    expect(links.map((link) => link.textContent)).toEqual([
      "Open standalone HTML",
      "Download PDF",
      "Live calculator",
      "Code and artifacts",
    ]);
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      paperHtmlUrl,
      paperPdfUrl,
      calculatorUrl,
      PAPER_REPO_URL,
    ]);
  });

  it("lets the embedded render run its own scripts so MathJax typesets the equations", () => {
    render(<PaperPage />);
    const frame = document.querySelector("iframe");
    const grants = frame.getAttribute("sandbox").split(" ");
    expect(grants).toContain("allow-scripts");
    expect(grants).toContain("allow-same-origin");
  });

  it("frames the manuscript in one sandboxed, lazy, white-backed iframe", () => {
    render(<PaperPage />);
    const frames = document.querySelectorAll("iframe");
    expect(frames).toHaveLength(1);
    const frame = screen.getByTestId("paper-embed");
    expect(frame.getAttribute("src")).toBe(paperHtmlUrl);
    expect(frame.getAttribute("title")).toBe(`${PAPER_TITLE} (manuscript)`);
    expect(frame.getAttribute("loading")).toBe("lazy");
    expect(frame.getAttribute("sandbox")).toBe(
      "allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox",
    );
    expect(frame.getAttribute("referrerpolicy")).toBe("same-origin");
    expect(frame.style.height).toBe("calc(100vh - 16rem)");
    expect(frame.style.minHeight).toBe("720px");
    expect(frame.style.background).toBe("rgb(255, 255, 255)");
  });

  it("closes with a back-to-top anchor and a second link to the manuscript", () => {
    render(<PaperPage />);
    expect(screen.getByRole("link", { name: "↑ Back to top" })).toHaveAttribute(
      "href",
      "#paper-top",
    );
    expect(document.getElementById("paper-top")).not.toBeNull();
    expect(
      screen.getByRole("link", { name: "Open manuscript in a new page" }),
    ).toHaveAttribute("href", paperHtmlUrl);
  });

  it("carries one identical version token on the iframe and every render link", () => {
    render(<PaperPage />);
    const renderRefs = [
      ...allLinks()
        .map((link) => link.getAttribute("href"))
        .filter((href) => href.includes("/paper/web/")),
      screen.getByTestId("paper-embed").getAttribute("src"),
    ];
    // Both standalone links, the PDF and the iframe.
    expect(renderRefs).toHaveLength(4);
    expect(new Set(renderRefs.map((ref) => ref.split("?v=")[1]))).toEqual(
      new Set([PAPER_VERSION]),
    );
    for (const ref of renderRefs)
      expect(ref).toMatch(/^.*\/paper\/web\/index\.(html|pdf)\?v=[^?&]+$/);
  });

  it("never links the manuscript's own external deployment", () => {
    render(<PaperPage />);
    for (const href of allLinks().map((link) => link.getAttribute("href")))
      expect(href).not.toContain(EXTERNAL_DEPLOYMENT);
  });

  it("declares article metadata with the canonical policyengine.org URL", () => {
    const canonical = "https://www.policyengine.org/us/spm-calculator/paper";
    expect(metadata.title).toBe(`${PAPER_TITLE} | PolicyEngine`);
    expect(metadata.alternates.canonical).toBe(canonical);
    expect(metadata.openGraph.type).toBe("article");
    expect(metadata.openGraph.url).toBe(canonical);
    expect(metadata.openGraph.siteName).toBe("PolicyEngine");
    for (const description of descriptions().map(normalize)) {
      expect(description).toContain("2.14 percent");
      expect(description).toContain("1.44 percent");
      expect(description).toContain("0.80 percent");
    }
  });
});

describe("embedded manuscript render", () => {
  it("ships the HTML, the PDF and the support files the HTML asks for", () => {
    const html = join(RENDER_DIR, "index.html");
    expect(existsSync(html)).toBe(true);
    expect(existsSync(join(RENDER_DIR, "index.pdf"))).toBe(true);
    expect(statSync(join(RENDER_DIR, "index.pdf")).size).toBeGreaterThan(10000);
    expect(readdirSync(join(RENDER_DIR, "index_files")).length).toBeGreaterThan(
      0,
    );
    const source = readFileSync(html, "utf8");
    const referenced = new Set(
      [...source.matchAll(/(?:src|href)="(index_files\/[^"]+)"/g)].map(
        (match) => match[1],
      ),
    );
    expect(referenced.size).toBeGreaterThan(0);
    for (const reference of referenced)
      expect(existsSync(join(RENDER_DIR, reference)), reference).toBe(true);
  });

  it("is the titled manuscript and resolves every asset relatively", () => {
    const source = readFileSync(join(RENDER_DIR, "index.html"), "utf8");
    expect(source).toContain(`<title>${PAPER_TITLE}</title>`);
    // A root-relative asset would break once the render is served under the
    // calculator's base path rather than at a domain root.
    expect([...source.matchAll(/(?:src|href)="(\/[^"]*)"/g)]).toHaveLength(0);
  });
});

describe("the app's own references to the paper", () => {
  const appSources = () => {
    const files = [];
    const walk = (dir) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) walk(path);
        else if (/\.(jsx?|mjs|json|xml)$/.test(entry.name)) files.push(path);
      }
    };
    for (const dir of ["app", "lib", "src", "tests"]) walk(dir);
    files.push("public/sitemap.xml", "public/data/release_config.json");
    return files;
  };

  it("points the calculator's methodology notes at the embedded paper", () => {
    const workbench = readFileSync(
      "src/components/CalculatorWorkbench.jsx",
      "utf8",
    );
    expect(workbench).toContain('from "@/src/paperVersion"');
    expect(workbench).toContain("Read the methods paper");
    expect(workbench).toContain("href={paperPageUrl}");
  });

  it("lists the paper in the sitemap", () => {
    expect(readFileSync("public/sitemap.xml", "utf8")).toContain(
      "<loc>https://policyengine.org/us/spm-calculator/paper</loc>",
    );
  });

  it("keeps the manuscript's external deployment out of the app entirely", () => {
    for (const file of appSources())
      expect(readFileSync(file, "utf8"), file).not.toContain(
        EXTERNAL_DEPLOYMENT,
      );
  });
});

const checkLead = (lead) => {
  expect(lead).toBeVisible();
  for (const element of lead.querySelectorAll("*"))
    if (element.textContent.trim()) expect(element).toBeVisible();
  expect(sentences(lead.textContent)).toEqual(LEAD_SENTENCES);
};

const checkClaims = (claims) => {
  const listed = new Set([...LEAD_SENTENCES, ...DESCRIPTION_SENTENCES]);
  for (const claim of claims.keys()) {
    expect(listed.has(claim), claim).toBe(true);
    expect(statesResult(claim), claim).toBe(true);
  }
};

const checkStale = (text, stale) =>
  expect(normalize(text), stale).not.toContain(stale);

describe("paper regression cases", () => {
  it("rejects a hidden start of the range", () => {
    const [before, after] = LEAD_SENTENCES.join(" ").split("4.17 to ");
    const { container } = render(
      <p>
        {before}
        <span hidden>4.17 to </span>
        {after}
      </p>,
    );
    expect(sentences(container.firstChild.textContent)).toEqual(LEAD_SENTENCES);
    expect(() => checkLead(container.firstChild)).toThrow();
  });

  it("rejects a supported claim absent from both sentence lists", () => {
    const extra = "Thresholds differ by 3 percent.";
    expect(() => checkClaims(new Map(SUPPORTED_CLAIMS).set(extra, extra))).toThrow();
  });

  it("rejects stale metadata separated by a nonbreaking space", () => {
    expect(() => checkStale("Within 2.29\u00a0percent", "2.29 percent")).toThrow();
  });

  it("versions every PDF link inside the manuscript", () => {
    const doc = new DOMParser().parseFromString(renderHtml(), "text/html");
    const links = Array.from(doc.querySelectorAll("a[href]"))
      .map((link) => link.getAttribute("href"))
      .filter((href) => /(?:^|\/)index\.pdf(?:[?#]|$)/.test(href));
    expect(links.length).toBeGreaterThan(0);
    for (const href of links) expect(href).toBe(`index.pdf?v=${PAPER_VERSION}`);
  });

  it("distinguishes cents from whole dollars in the renter exclusion", () => {
    const source =
      "We leave unassisted renters who pay under $50 a month, and assisted renters who report no rent, out of the fit.";
    expect(
      pairProblems(source.replace("$50", "$.50"), source, manuscriptParagraphs()),
    ).toEqual(["the numbers differ"]);
  });

  it.each([
    ["Thresholds differ by thirty percent.", ["thirty"]],
    ["Thresholds differ by 2019–2025 dollars.", ["2019", "2025"]],
    ["Once the study ends, we report results.", []],
  ])("checks descriptive numbers in %s", (sentence, expected) => {
    expect(unapprovedNumbers(sentence)).toEqual(expected);
  });
});
