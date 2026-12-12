# CE threshold choice ratios

Before it applies the SPM threshold formula to CE Interview data, BLS makes
a series of choices. This module varies five of them. BLS pools five years
of interviews, ending with the first quarter of the threshold year. It
brings each year's spending to the threshold year with its FCSUti price
index. It estimates from consumer units with children. It averages over the 47th to 53rd percentile range of
equivalized FCSUti spending. And it takes each tenure group's shelter and
utilities mean from that group's units within the pooled range.

`spm_calculator.ce_choices` reruns the out-of-pocket replication in
[the September 8 experiment](current-ce-replication.md) under alternatives
to each choice, and `scripts/build_ce_choice_ratios.py` writes, for every
combination and each threshold year from 2019 to 2025, the replication's
threshold over its threshold under BLS's choices. A consumer multiplies
BLS's published threshold by that ratio. BLS's choices give a ratio of
exactly 1, so they reproduce BLS's published thresholds.

The receipt is
[ce_choice_ratios_2019_2025.json](../spm_calculator/data/current/ce_choice_ratios_2019_2025.json).
PolicyEngine's Poverty Explorer (`PolicyEngine/povcalc`) imports it.

## Choices and options

BLS's option comes first.

| Choice | Options |
|---|---|
| Number of CE years | five, three or one |
| Lag of the window | window ends in Q1 of the threshold year, of the year before, or of the year after |
| Price index for each CE year's spending | the replication's FCSUti composite, or the CPI-U all items |
| Estimation sample | units with children, units with exactly two children, or all units |
| Percentile range | 47th to 53rd, 45th to 55th, 40th to 60th, or 30th to 36th |
| Tenure groups within the range | each group's units within the pooled range; each group's own range of its own FCSUti; rent-free units added as renters; or rent-free units added as owners without mortgages |

The grid holds all 864 combinations, because combined effects are not
products of single-choice effects. Each available cell holds four ratios,
any of which may be null: renters, owners with mortgages, owners without
mortgages, and the pooled threshold, the band-weighted mean of the three
tenure thresholds.

## Receipt layout

- `cells[year][key]` is either a list of four ratios in `ratio_order`,
  with null for a value that does not ship, or `{"unavailable": reason}`.
  A key joins the options in `key_order` with `|`.
- `cell_standard_errors[year][key]` lists the four standard errors, null
  where the ratio is null, for every cell that is a list.
- `cell_diagnostics[year][key]` lists the band's interviews and each tenure
  group's interviews in the range it uses, in `diagnostic_order`.
- `suppressed[year][key]` says in words why a listed cell's nulls are null;
  `no_standard_error[year][key]` names each value a replicate weight left
  without a threshold, and the first replicate that did. Both describe
  cells that are lists; an unavailable cell carries its whole reason under
  `unavailable`.
- `single_choice[key]` repeats all of that, by year, for the cells that
  change one choice; an unavailable year holds only its reason.
- `baseline[year]` holds the replication's thresholds under BLS's choices,
  which reproduce the archived receipt.

## How the module mirrors the replication

`ce_threshold.py` is sealed: the canonical forecast fixes its code
identity. `ce_choices.py` calls its public functions unchanged to
normalize the sample, classify tenure and bring spending forward, and its
`estimate` repeats `estimate_thresholds` operation for operation with the
percentile range and tenure rule as arguments. The builder runs `estimate`
for every cell, BLS's choices included.
Tests check that BLS's choices reproduce `estimate_thresholds` bit for bit,
and the builder checks that, for every year, they reproduce the archived
receipt's three tenure thresholds and its band's interview count exactly.
The archived receipt has no pooled threshold to check.

Where a choice leaves a value without units, the module reports it
missing instead of falling back to another rule:

- The cached CE files run from 2014Q2 to 2025Q1, so a five-year window with
  a two-year lag is unavailable for 2019, and no lag is unavailable for
  2025.
- A cell is unavailable when its sample or its percentile range holds no
  interviews, or when none of its four values survives the rules below.
- A tenure group with no interviews in the range it uses has no threshold,
  where `estimate_thresholds` would fall back to the pooled shelter mean.
  Under the pooled band and the rent-free rules, that group has no weight
  in the pooled band either, and the pooled threshold mixes the other
  groups by theirs, so the pooled ratio stays. Under own bands the pooled
  ratio needs every group's own-range threshold, so it has no value then:
  the rule below nulls it whenever any group is thin, and an empty group
  is.

A ratio that rests on fewer than `MIN_GROUP_ROWS` interviews is null. In a
listed cell its reason is under the receipt's `suppressed` key; a cell with
no value left is unavailable, with its reason under `cells`. Every threshold takes
1.2 × FCSUti − SU from the pooled band, so every ratio rests on the band's
interviews, and a tenure ratio on its group's in the range it uses too.
Under BLS's tenure rule and the rent-free rules, the pooled threshold
equals 0.82 × 1.2 × the band's mean FCSUti, so the pooled ratio rests on
the band alone. Under own bands it mixes every group's own-range mean, so
it rests on every group. That is conservative for a group with no
interviews in the pooled band, which adds nothing to it. A consumer that
splits thresholds by tenure needs the three tenure ratios; one that pools
needs only the pooled ratio.

No ratio ships without its standard error. A value that a replicate weight
leaves without a threshold is null too. In a listed cell,
`no_standard_error` names the value and the first replicate that left it
without one, and `suppressed` gives the reason in words. A cell whose four values are all null is
unavailable. Every replicate weight must leave the baseline with all four
thresholds, since each ratio divides by them; the builder stops otherwise.

`MIN_GROUP_ROWS` is 30. In the committed grid, a tenure ratio resting on
30 to 49 interviews has a median standard error of about 3 percentage
points. In an exploratory build of the same estimator without the floor,
which is not committed and so cannot be checked from the receipt, the
median was about 6 points below 10 interviews and about 4 points from 20
to 29, and the replicate failures all came in one-year windows where owners
without a mortgage had fewer than 10 interviews in the range. Changing one
choice moves a threshold by anywhere from under 0.1 to about 20 percent, so
below the floor the sampling error rivals most of the effects a value would
report.

## Standard errors

The builder reruns every available cell and the baseline under each of the
CE's 44 balanced repeated replication weights, takes the ratio within each
replicate, and reports the standard BRR standard error of each ratio. These
cover the sampling error of the ratio. They do not cover the replication's
own approximations, listed under the receipt's `limitations`.

## Limitations

The ratios measure the replication's response to a choice, not BLS's. The
replication leaves out home internet and BLS's in-kind benefit
imputations, deflates by collection-year annual averages, and sits up to
about 2.8 percent from BLS's published thresholds. The receipt's
`price_index_diagnostic` reports how far the baseline moves when BLS's
posted FCSUti index replaces the replication's composite.

## Rebuilding

Build the receipt from a clean checkout of the commit it will record. The
builder needs the cached CE ZIPs (`intrvw14.zip` through `intrvw24.zip`)
in `~/.cache/spm-calculator/ce-pumd`:

```sh
python scripts/build_ce_choice_ratios.py
```

Then build again the same way from a second, fresh checkout of that
commit, and commit the receipt only if the two agree in every field except
`generated_on` and `runtime_seconds`. For the committed receipt, that
second build matched in every field except `runtime_seconds`.

To compare the two receipts, run:

```sh
python scripts/compare_ce_choice_receipts.py first.json second.json
```

It exits 0 when they agree everywhere except those two fields. Otherwise it
lists each JSON path that differs, with both values, and exits 1.

The receipt records the commit, the SHA-256 of every repository module the
builder loads and of each input file it reads (the CPI series, the
archived receipt and the published threshold series, hashed from the bytes
it parsed), and the SHA-256 of every CE bundle and quarter it read.
Before it loads any CE data, the builder refuses to write the receipt
unless those modules and inputs match the commit's bytes and the modules
it loaded are exactly the ones it hashes. It hashes the cached bundles
before parsing any, under the names the loader opens, so on a
case-insensitive file system an entry spelled `INTRVW14.zip` counts as
the `intrvw14.zip` the loader reads through it. It stops if a quarter
comes from another file, or if the code, the commit or a bundle changes
during the run.

Python runs a module's cached bytecode when the cache records the source's
size and modification second, so an edit that keeps both would leave
bytecode running in place of the source the receipt hashes. Run as a
script, as above (any spelling of `python [options] [--] <script>` or
`python [options] -m scripts.build_ce_choice_ratios` that CPython reads
the same way), the builder therefore restarts itself under
`python -B -X pycache_prefix=<new empty directory>` before it loads any
repository module, so every module compiles from its source. The
restarted run removes that directory once it has checked that it is
empty, before it loads numpy or pandas, since `-B` keeps Python from
writing there, so only a signal in the restart's first fraction of a
second leaves it behind. A run already under `-B` with an
empty `PYTHONPYCACHEPREFIX` goes on without restarting. A run started any
other way, such as through `runpy`, IPython's `%run` or an import that
calls `main()`, does not restart, since rerunning its command line would
rerun the program that started it. The builder refuses to write the
receipt from such a run unless Python could read no bytecode when the
builder loaded, and no module the receipt hashes, other than the builder,
had loaded before it: such a module may hold code from bytecode, or from
before the checkout changed, that the receipt's hashes do not describe.

The builder opens the receipt's directory when it starts, and the
destination's when that is another, and writes through those handles: a
new file, with the usual permissions (0644 under the default umask),
created inside the directory and renamed into place, so renaming the
directory or changing a link during the run cannot move the write. It
checks whether the destination names the receipt at the start and, for a
diagnostic grid, again at the end, both through those handles and by the
two paths as they resolve then, and a match either way counts, so a link
changed before the end check can neither move the check away from the
write nor move the receipt's path onto the diagnostic grid unseen. The end
check comes before the grid is serialized and renamed into place, and a
link changed after it can still move the receipt's path onto the grid. Any
name for the receipt counts as the receipt: its file name spelled in
another case or another Unicode normalization, a hard link, a symbolic
link to it, even before it exists, or the place a symbolic link at the
receipt's path leads, even a dangling one, after up to 40 links in the
chain of names (unlike the kernel's lookup, the count leaves out links
inside the directories on the way, and a chain of relative links whose
joined path outgrows the system's limit stops early). The builder folds
case and normalization on every file system, but only in the file name
and, for a link to a place not made yet, in the names of directories that
do not exist: an existing directory counts by its identity, so on a
case-sensitive file system a file name that differs from the receipt's
only in case counts as the receipt, while a directory spelled in another
case is another directory. Given such a name, the builder writes the
receipt itself and reports the receipt's path. `--skip-standard-errors`
drops the replicate runs, which take most of the time; its grid is a
diagnostic, so the builder refuses to write it to any name for the
receipt.

The committed-grid tests in `tests/test_ce_choices.py` check the receipt's
records and structure. The receipt must list every module the builder
hashes, with the hashes of this checkout's files. Its CE bundles and
quarters must have the hashes, members and row counts the archived
replication receipt records. Every combination must be listed, with the
baseline exactly 1. Every shipped value needs a finite standard error,
positive for any ratio other than the baseline's that differs from 1. Every
null needs a named reason. A diagnostic grid fails these tests. They do
not recompute the ratios, which would need the CE files, so they cannot show
that the listed code produced the receipt's values; the matching second
build does that.

These checks catch honest mistakes: uncommitted edits, stale inputs or
bytecode, a cache whose files differ from the ones the replication read,
the wrong checkout or path, another name for the receipt, and a
diagnostic run aimed at the receipt. They do not defend against a process
that edits files or links and restores them while the build runs, or that
changes one between a check and the step it guards.

`tests/test_build_ce_choice_ratios.py` runs the builder on synthetic
quarters and checks how it assembles the grid: every cell's availability,
ratios, nulls, reasons and standard errors against a fresh computation from
the same estimator functions, without the builder's caches. The estimator
itself is checked in `tests/test_ce_choices.py`.
