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
  text.replaceAll("\u2019", "'").replace(/\s+/g, " ").trim();

const sentences = (text) => normalize(text).split(/(?<=[.?!])\s+(?=[A-Z(])/);

// The visible text of the embedded manuscript, split into sentences.
const manuscriptSentences = () => {
  const decoder = document.createElement("textarea");
  decoder.innerHTML = readFileSync(join(RENDER_DIR, "index.html"), "utf8")
    .replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, " ")
    .replace(/<[^>]+>/g, " ");
  return sentences(decoder.value);
};

// A decimal, read as a whole number with its unit and direction, so "2.8"
// does not match inside "-2.83%" and "2.71" does not match inside
// "$41,322.71".
const DECIMAL = /(?<![\d.,])(\d+\.\d+)(?!\d|\.\d)( percent(?: (?:below|above))?)?/g;
const DIRECTION = /\b(below|above|short|exceeds?|trails?)\b/g;
const escapeRegExp = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// True when one manuscript sentence carries every decimal in the claim, each
// with the same unit and direction, and every direction word the claim uses.
const supports = (claim, sentence) =>
  [...claim.matchAll(DIRECTION)].every(([word]) =>
    new RegExp(`\\b${word}\\b`).test(sentence),
  ) &&
  [...claim.matchAll(DECIMAL)].every(([, figure, unit = ""]) =>
    new RegExp(
      `(?<![\\d.,])${escapeRegExp(figure + unit)}(?!\\d|\\.\\d)`,
    ).test(sentence),
  );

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

  it("ties each sentence with a decimal to a manuscript sentence with the same figures and direction", () => {
    render(<PaperPage />);
    const lead = screen.getByRole("heading", { level: 1 }).nextElementSibling;
    const manuscript = manuscriptSentences();
    const claims = [lead.textContent, ...descriptions()]
      .flatMap(sentences)
      .filter((claim) => /\d\.\d/.test(claim));
    expect(claims.length).toBeGreaterThanOrEqual(3);
    for (const claim of claims)
      expect(
        manuscript.some((sentence) => supports(claim, sentence)),
        claim,
      ).toBe(true);
  });

  it("rejects a figure found only inside a larger number or with another direction", () => {
    const manuscript = manuscriptSentences();
    for (const claim of [
      "Our thresholds land within 2.71 percent of BLS's.",
      "Our thresholds land within 2.8 percent of BLS's.",
      "Across all 21 tenure-years, our thresholds range from 2.14 percent above BLS's published thresholds to 1.44 percent below them.",
      "With out-of-pocket spending alone, they fall short of BLS's by 4.18 to 7.28 percent.",
      "With out-of-pocket spending alone, they exceed BLS's by 4.17 to 7.28 percent.",
    ])
      expect(
        manuscript.some((sentence) => supports(claim, sentence)),
        claim,
      ).toBe(false);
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
