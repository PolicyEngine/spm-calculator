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

// Each sentence of the lead or the descriptions that states a figure, word
// for word, with the manuscript sentence that states the same result. A claim
// whose figure, sign, unit or direction changes no longer matches its entry,
// so the test fails until someone pairs the new wording with the manuscript.
const SUPPORTED_CLAIMS = new Map([
  [
    "Across all 21 tenure-years, our thresholds range from 2.14 percent below BLS's published thresholds to 1.44 percent above them, with a mean absolute deviation of 0.80 percent.",
    "Across all 21 tenure-years, our thresholds range from 2.14 percent below BLS's published thresholds to 1.44 percent above them, with a mean absolute deviation of 0.80 percent.",
  ],
  [
    "With out-of-pocket spending alone, they fall short of BLS's by 4.17 to 7.28 percent.",
    "With out-of-pocket spending alone, our thresholds fall short of BLS's by 4.17 to 7.28 percent.",
  ],
  [
    "Across 21 tenure-years, our thresholds range from 2.14 percent below the published thresholds to 1.44 percent above them, with a mean absolute deviation of 0.80 percent.",
    "Across all 21 tenure-years, our thresholds range from 2.14 percent below BLS's published thresholds to 1.44 percent above them, with a mean absolute deviation of 0.80 percent.",
  ],
]);

// A sentence states a figure when a number other than a year or the paper's
// revision remains in it.
const statesFigure = (sentence) =>
  /\d/.test(
    sentence.replaceAll(PAPER_REVISION, "").replace(/\b(?:19|20)\d{2}\b/g, ""),
  );

const claimsIn = (texts) => texts.flatMap(sentences).filter(statesFigure);

// The manuscript's prose, one block per paragraph outside tables and
// navigation, so no sentence runs across a table or into a heading.
const manuscriptParagraphs = () =>
  Array.from(
    new DOMParser()
      .parseFromString(
        readFileSync(join(RENDER_DIR, "index.html"), "utf8"),
        "text/html",
      )
      .querySelectorAll("p"),
  )
    .filter((paragraph) => !paragraph.closest("table, nav"))
    .map((paragraph) => normalize(paragraph.textContent));

const NUMBER = /-?\d[\d,]*(?:\.\d+)?/g;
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
        expect(text, stale).not.toContain(stale);
  });

  it("pairs each sentence that states a figure with the manuscript sentence behind it", () => {
    render(<PaperPage />);
    const lead = screen.getByRole("heading", { level: 1 }).nextElementSibling;
    const claims = claimsIn([lead.textContent, ...descriptions()]);
    expect(claims).toHaveLength(5);
    expect(new Set(claims)).toEqual(new Set(SUPPORTED_CLAIMS.keys()));
    const paragraphs = manuscriptParagraphs();
    for (const claim of claims)
      expect(
        pairProblems(claim, SUPPORTED_CLAIMS.get(claim), paragraphs),
        claim,
      ).toEqual([]);
  });

  it("flags every reworded figure as a claim the table must pair", () => {
    for (const claim of [
      "Our thresholds land within 2.71 percent of BLS's.",
      "Our thresholds land within 3 percent of BLS's.",
      "Across all 21 tenure-years, our thresholds range from 2.14 percent above BLS's published thresholds to 1.44 percent below them.",
      "With out-of-pocket spending alone, they exceeded BLS's by 4.17 to 7.28 percent.",
      "With out-of-pocket spending alone, they fall short of BLS's by 4.17 to 7.28 percentage points.",
      "With out-of-pocket spending alone, they fall short of BLS's by 4.17 percent to 7.28 percent.",
      "The mean absolute deviation is -0.80 percent.",
      "Our thresholds differ by 9,999.99 percent.",
    ]) {
      expect(claimsIn([claim]), claim).toEqual([claim]);
      expect(SUPPORTED_CLAIMS.has(claim), claim).toBe(false);
    }
    expect(
      claimsIn([`We rebuild the 2019 through 2025 thresholds at commit ${PAPER_REVISION}.`]),
    ).toEqual([]);
  });

  it("rejects a pair whose sentences differ in figure, sign, unit or direction", () => {
    const paragraphs = manuscriptParagraphs();
    const [range, outOfPocket] = SUPPORTED_CLAIMS.values();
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
      ["The mean absolute deviation is -0.80 percent.", range],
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

  it("reads the manuscript's prose without its tables", () => {
    const paragraphs = manuscriptParagraphs();
    expect(paragraphs.length).toBeGreaterThan(40);
    for (const source of new Set(SUPPORTED_CLAIMS.values()))
      expect(
        paragraphs.filter((paragraph) => sentences(paragraph).includes(source)),
        source,
      ).not.toHaveLength(0);
    // The sample-steps table holds this cell; no prose paragraph does.
    const cell = "-1.35% to -0.20%";
    expect(
      readFileSync(join(RENDER_DIR, "index.html"), "utf8").includes(cell),
    ).toBe(true);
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
    for (const description of [
      metadata.description,
      metadata.openGraph.description,
    ]) {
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
