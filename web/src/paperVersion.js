// Single source of truth for the embedded manuscript snapshot.
//
// `web/public/paper/web/` holds a Quarto render of
// PolicyEngine/spm-threshold-paper at the revision below. The wrapper links
// and iframe use PAPER_VERSION to distinguish cached snapshots. When copying
// a new render, bump both constants and set Quarto's relative PDF link in
// index.html to index.pdf?v=<PAPER_VERSION>. paperEmbed tests the copied link.

export const PAPER_REVISION = "72ec9e9";
export const PAPER_REVISION_DATE = "2026-12-17";

export const PAPER_VERSION = `${PAPER_REVISION}-${PAPER_REVISION_DATE.replaceAll("-", "")}`;

export const PAPER_TITLE =
  "Replicating Supplemental Poverty Measure thresholds from public data";
export const PAPER_AUTHORS = "Max Ghenis, PolicyEngine";
export const PAPER_REPO_URL =
  "https://github.com/PolicyEngine/spm-threshold-paper";

// Build every in-app URL from the deployed base path rather than relative to
// the current page: /paper is exported with and without a trailing slash, so a
// page-relative href would resolve differently depending on which one the
// visitor landed on. Both the standalone origin and the policyengine.org zone
// mount the app at this same base path.
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

export const paperHtmlUrl = `${basePath}/paper/web/index.html?v=${PAPER_VERSION}`;
export const paperPdfUrl = `${basePath}/paper/web/index.pdf?v=${PAPER_VERSION}`;
export const calculatorUrl = `${basePath}/`;
export const paperPageUrl = `${basePath}/paper/`;
