# CE threshold choice ratios

BLS makes five choices before it applies the SPM threshold formula to CE
Interview data. It pools five years of interviews, ending with the first
quarter of the threshold year. It brings each year's spending to the
threshold year with its FCSUti price index. It estimates from consumer
units with children. It averages over the 47th to 53rd percentile range of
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
products of single-choice effects. Each available cell holds four ratios:
renters, owners with mortgages, owners without mortgages, and the pooled
threshold, the band-weighted mean of the three tenure thresholds.

## How the module mirrors the replication

`ce_threshold.py` is sealed: the canonical forecast fixes its code
identity. `ce_choices.py` calls its public functions unchanged where a
choice leaves them alone, and repeats `estimate_thresholds` operation for
operation where a choice changes the percentile range or the tenure rule.
Tests check that BLS's choices reproduce `estimate_thresholds` bit for bit,
and the builder checks that they reproduce the archived receipt's
thresholds and band counts exactly for every year.

Where a choice leaves a cell without units, the module reports the cell
unavailable instead of falling back to another rule:

- The cached CE files run from 2014Q2 to 2025Q1, so a five-year window with
  a two-year lag is unavailable for 2019, and no lag is unavailable for
  2025.
- A cell is unavailable when its percentile range, or a tenure group within
  it, holds no interviews.
- A cell is unavailable when a replicate weight leaves a tenure group with
  no interviews in the range, since it then has no standard error.

A ratio that rests on fewer than `MIN_GROUP_ROWS` interviews is null, with
its reason under the receipt's `suppressed` key. A tenure ratio rests on
its group's interviews in the range it uses. Under BLS's tenure rule and
the rent-free rules, the pooled threshold equals 0.82 × 1.2 × the band's
mean FCSUti, so the pooled ratio rests on the whole band; under own bands it
mixes every group's mean, so it rests on every group. A consumer that
splits thresholds by tenure needs the three tenure ratios; one that pools
needs only the pooled ratio. No ratio ships without its standard error.

`MIN_GROUP_ROWS` is 30. In the first full build, every replicate failure
came in a one-year window where owners without a mortgage had fewer than
10 interviews in the range. A tenure ratio's standard error fell steadily
with its group's interviews: its median was about 6 percentage points below
10 interviews, about 4 points from 20 to 29, and about 3 points from 30 to
49. Changing one choice moves a threshold by anywhere from under 0.1 to
about 20 percent, so below the floor the sampling error rivals most of the
effects a value would report.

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

The builder needs the cached CE ZIPs (`intrvw14.zip` through
`intrvw24.zip`) in `~/.cache/spm-calculator/ce-pumd`:

```sh
python scripts/build_ce_choice_ratios.py
```

`--skip-standard-errors` drops the replicate runs, which take most of the
time.
