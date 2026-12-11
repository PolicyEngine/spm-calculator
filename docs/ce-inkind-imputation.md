# CE in-kind benefit imputation

BLS adds five imputed in-kind benefits to each consumer unit's out-of-pocket
FCSUti before it estimates SPM thresholds: school lunch (NSLP), WIC, LIHEAP,
broadband subsidies and rental assistance. It leaves SNAP out because it
assumes households spend SNAP's EBT benefits like cash, so reported food
spending already includes them ([BLS SPM thresholds
page](https://www.bls.gov/pir/spmhome.htm)). We implement BLS's description of
its imputation as an optional stage of the package's [CE
replication](current-ce-replication.md), which omits all five benefits and home
internet spending by default. We add home internet from the CE's detailed
expenditure file and rerun the 2019–2025 thresholds three ways: without home
internet or benefits, with home internet, and with home internet and benefits.
We then measure each step's effect on the replication's gap to BLS's corrected
thresholds and on threshold growth.

- We estimate that home internet raises the replication's thresholds by
  1.5–2.4% for renters, 1.7–2.1% for owners with mortgages and 0.3–4.0% for
  owners without mortgages. With home internet and without benefits, we
  estimate that our in-band home internet comes within 4.1% of BLS's in every
  year, and that renters and owners with mortgages land within about 1% of
  BLS's corrected levels and owners without mortgages 2.0–4.5% above.
- We estimate that imputed benefits then raise thresholds by 0.5–3.5% and carry
  them 2.2–7.1% above BLS's for every tenure in every year. When we give each
  component its part of BLS's 1.2 multiplier, we estimate that our shelter term
  supplies at least 59% of each gap, and our rental assistance adds to the
  renter gap. BLS's papers define shelter, utilities and food more narrowly
  than the replication does, and under the summary-level definition runs
  (`package_bls_definition` and `fcsuti_bls_definition`, which depart from
  Garner and Munoz (2021, footnote 1) on clothing, restaurant alcohol from
  2023Q2 and non-primary-residence items in FMLI summaries), we estimate that
  the replication with home internet and benefits spans −0.37 to +2.76% of BLS
  with the package CPI (19 of 21 cells above BLS) and +0.45 to +2.76% with
  BLS's FCSUti index (all 21 above). Rebuilding food, shelter and utilities
  from item-level records (`fcsuti_item_level`, with stated readings and
  assumptions) spans −2.14 to +1.44% of BLS (mean absolute deviation 0.80%, 8
  of 21 above).
- We estimate that home internet changes 2022–2025 threshold growth by −0.54
  points for renters, +0.01 for owners with mortgages and +4.33 for owners
  without mortgages. Owners without mortgages hold less than a tenth of our
  band by weight, so units entering and leaving it move their in-band shelter
  and utilities. We estimate that imputed benefits then change growth by −0.26,
  −0.19 and −1.62 points, each within one standard error of zero.
- When we deflate with BLS's FCSUti index instead of the package's composite
  CPI, we estimate that the replication without home internet or benefits lands
  within 0.7 points of BLS's 2022–2025 growth for every tenure. With home
  internet and BLS's index, we estimate that renters' growth trails BLS's by
  1.0 points and that owners' runs 0.5 and 2.4 points ahead.
- We compute BLS's in-band dollars from its published shares. We estimate that
  our imputed total exceeds BLS's through 2024 and trails it in 2025. From 2022
  to 2025, BLS's imputed benefits rise \$401, and we estimate that ours rise
  \$141 and that removing imputed terms from both narrows the renter growth
  shortfall from −2.58 to −1.09 points.

## Method

BLS has not published its imputation code. Its methods page describes the
current models briefly, and [Garner and Gudrais
(2018)](https://www.bls.gov/osmr/research-papers/2018/pdf/ec180100.pdf)
document an earlier version: its participation covariates, five pooled years
of CPS ASEC households with state fixed effects, and a two-step rent
regression. The models here follow the methods page, the Census SPM
technical documentation that BLS cites for benefit values, and USDA program
data, with covariates that both surveys measure. Each threshold year T uses
CE collection quarters (T−5)Q2 through TQ1. A collection quarter (y, q)
covers reference year y when q ≥ 2 and y − 1 when q = 1, and the imputation
for reference year r draws donors from the CPS ASEC of survey year r + 1.

| Component | Participation | Value | Enters |
|---|---|---|---|
| School lunch (NSLP) | Logit on CPS households with a member aged 5–18 (`HFLUNCH`). The CE universe applies only the age rule, as BLS does. | Hot deck from participating CPS households in the same state, SNAP, below-150%-of-poverty and child-count cell (when a cell has fewer than five donors or the CE withholds the unit's state, widening from state to region, then across numbers of children, then across regions, and last to all donors), scaled to the CE unit's children aged 5–18. Donor values: Census's `SPM_SCHLUNCH` for reference years 2018 onward; for earlier years, the traditional formula (USDA reimbursement plus donated-food value per lunch, weighted 5/9 spring and 4/9 fall school year, times 179 days, for each child receiving lunch; free below 150% of the official poverty line, otherwise free or reduced with equal probability). | FCSUti |
| WIC | Logit on CPS households in the WIC universe | Census's participant rule (all children under 5, plus the mother of a child aged 0–1 when the unit includes a woman 15 or older, otherwise one pregnant woman) × 12 × the state's fiscal-year average monthly food cost per person from the Census SPM team (where the CE withholds the state, the weighted mean for states in the unit's region and quarter that had not finished WIC EBT). Zero from reference year 2020, and earlier where the state finished WIC EBT before the middle of the reference period. | FCSUti |
| LIHEAP | Logit on all CPS households | Predictive mean matching on household-reported `HENGVAL` | FCSUti and SU |
| Broadband (EBB, ACP) | Logit on all CPS households, reference years 2022 onward | Predictive mean matching on Census's assigned `SPM_BBSUBVAL` | FCSUti |
| Rental assistance | CE renters reporting `GOVTCOST` or `PUBLHOUS` in the rent file | Weighted Tobit of log monthly rent paid on unit characteristics, with assisted units censored from above at their rent paid. Benefit = 12 × (imputed market rent − rent paid). | FCSUti and SU |

Participation models share one covariate set that both surveys measure:
income relative to the official poverty threshold, SNAP, public
assistance, SSI and housing-assistance receipt, tenure, household size,
counts of children under 5, children aged 5–18, members 65 and over and
earners, and the reference person's age, sex, race, Hispanic origin and
education. Each model uses state indicators where the CE identifies the
state, region indicators where it identifies only the region, and neither
otherwise. Garner and Gudrais (2018) also use marital status, employment
status, disability, single parenthood, Medicaid and urban residence, which
these models omit. A CE unit receives SNAP when it reports an amount
(`JFS_AMT`), CE completes one (`JFS_AMTM`) or it reports months of
receipt (`FS_MTHI`). Census's school lunch values carry its COVID-era
methods for virtual schooling and P-EBT (Shrider 2021, 2022, 2023), which
BLS also says it follows, and its universal-free-meal and summer EBT
rules.

Predictive mean matching fits a weighted regression of log amount on
CPS recipients, then gives each imputed CE recipient the amount of one
of the five CPS recipients nearest to it in predicted value, chosen by
the unit's hashed draw. A unit beyond either end of the donor range
draws from the five end donors, never from repeated copies of one.

When no CPS donor in a program's universe participates in a reference
year, or every one does, the logit has no finite estimate. The stage then
gives every CE unit in the universe that constant outcome and records it
in the diagnostics. Broadband reaches the first case once Census's values
fall to zero after the ACP ended.

BLS adds broadband subsidies from the 2023 thresholds, with underlying data
from 2022 ([thresholds
workbook](https://www.bls.gov/pir/spm/spm_thresholds.xlsx), footnote 3), so
we impute them from reference year 2022. Census values them from reference
year 2021, when the Emergency Broadband Benefit began.

The WIC universe follows BLS: a woman aged 15–45, or a child under 5 with
a woman aged 15 or older. From the 2025 thresholds BLS drops the woman
requirement for units with children under 5, so `for_target` applies the
older rule to earlier targets. BLS adds WIC only "if a state has not fully
implemented WIC via electronic benefit transfer"
([SPM thresholds methods](https://www.bls.gov/pir/spmhome.htm)). In the
Healthy, Hunger-Free Kids Act of 2010, Congress required each WIC state
agency to implement EBT statewide by October 1, 2020, unless the Secretary of
Agriculture granted it an exemption ([42 U.S.C.
1786(h)(12)(B)–(C)](https://www.law.cornell.edu/uscode/text/42/1786)). For
reference years before 2020, we compare each state's statewide date, from
FNS's December 2022 WIC EBT status report (in `data/inkind/`), with the
middle of the unit's reference period. Where the CE withholds the state, we
count the unit's state as finished with probability equal to the weighted
share of known-state units in its region and collection quarter whose state
had finished. A unit whose region the CE also withholds shares its cell with
no known-state unit, so we count it as finished. From reference year 2020, the year of the statutory deadline,
we add no WIC in any state, even where the middle of a unit's reference
period falls before the deadline. Six states finished during 2020 before
October 1, from Hawaii in June to Illinois in September. FNS dates six other
states and DC after the deadline, from Utah in November 2020 to Georgia in
October 2022. In both groups, we would add WIC to some units if we applied
BLS's rule state by state; we add none from reference year 2020 instead. With
each state's own date in every year, we estimate that mean WIC per unit rises
by \$2.07–\$3.45 for the 2021–2025 targets. We estimate that those thresholds
move by −\$9 to +\$19 (−0.03% to +0.06%) as the added WIC moves units into and
out of the band, and that 2022–2025 growth changes by 0.03 points or less. For
its 2025 thresholds, BLS counts \$1.80 of WIC per unit in the band.

We value WIC with each state's average monthly food cost per person in the
fiscal year that shares the reference year's number. The U.S. Census Bureau
SPM team compiled these state averages from USDA FNS WIC program data and
shared them with us (personal communication, November 16, 2026);
`data/inkind/census_wic_state_monthly_cost.csv` holds the table as received.
Census values WIC with state-level averages from USDA ([Census SPM technical
documentation](https://www2.census.gov/programs-surveys/supplemental-poverty-measure/datasets/spm/spm_techdoc.pdf)),
and BLS says the WIC values it assigns are those it receives from Census
staff. We apply the state averages to every reference year in which we assign
WIC. Units get WIC only in states that had not finished WIC EBT, and across
those units the state costs average more than USDA's national figure: for
reference years 2014–2019, the CE-weighted mean monthly cost per person across
WIC-universe units without EBT is \$44.52–\$45.55, against USDA's
\$40.90–\$43.64. Compared with the national average, we estimate that the state averages raise
mean WIC per unit by 5–10% for the 2019–2024 targets and move those thresholds
by −\$8 to +\$13 (−0.03% to +0.04%). Where the CE withholds the state, the
unit takes the weighted mean value of the known-state units in its region and
collection quarter whose state had not finished WIC EBT: the units whose
weight sets its chance of not having finished. In reference years 2014–2019,
the CE withholds the state of 181–888 WIC-universe units a year that we count
as not having finished EBT, and 8–103 of them get WIC in each implicate.

BLS fits a limited dependent variable model that treats assisted renters'
rents as censored from above, and values the benefit as imputed market rent
less rent paid. Garner and Gudrais (2018) document an earlier two-step
model. They fit a logistic regression for paying market rent, regress log
rent on building characteristics and that regression's Mills ratio among the
renters who pay it, with state and year effects, and predict a market rent
for each assisted unit. We fit our rental model to renters in each
reference year: unassisted units with rent of at least \$50 a month enter as observed,
and assisted units that report rent enter as censored at their rent paid. Rent paid is the rent file's three-month
rent (`QRT3MCMX`) summed over the unit's records and divided by three.
That sum equals the unit's rent-of-dwelling expenditure, UCC 210110,
which a test checks on cached CE data; the FMLI summary of rented
dwellings (`RENDWEPQ + RENDWECQ`) also counts maintenance, insurance and
other costs. Covariates cover bedrooms, bathrooms,
building type, urbanicity, population size, state (or region where the
CE suppresses the state) and quarter. Each assisted unit's market rent is
a draw from the fitted distribution above its rent paid.

Five implicates draw the logit, matching-regression and Tobit parameters
from their estimated sampling distributions (proper multiple imputation),
and each implicate draws its own school lunch donors. Unit-level draws
hash the unit's `NEWID` with the seed, the component and the implicate;
parameter draws seed from the component, reference year and implicate.
Models fit on rows sorted by key, so results do not depend on row order
and repeat exactly.

### Home internet

BLS's FCSUti also counts "home internet service expenditures" ([SPM thresholds
methods](https://www.bls.gov/pir/spmhome.htm)). The FMLI file has no internet
summary, so the package's replication omits them. We take each unit's
three-month cost for UCC 690114, "Computer information services", from the MTBI
expenditure file in the same CE bundle and quarter, multiply it by four and add
it to FCSUti but not SU. BLS's CE-to-CPI concordance ([CPI Handbook of Methods,
Appendix
5](https://www.bls.gov/cpi/additional-resources/ce-cpi-concordance.htm)) maps
that UCC to ELI EE031, "Internet access and other information services". It
maps UCC 690116, internet services away from home, to the same ELI. We leave
690116 out because BLS counts home internet. Among units with children, 690116
would add 0.45–1.24% to 690114 spending in each target year's window, and
0.45–1.25% in the replication's estimation sample. In the band with home
internet and without benefits, and with the package CPI, we estimate that our
690114 alone comes within 0.1% of BLS's home internet for the 2019 thresholds
and exceeds it by 0.9–4.1% for 2020–2025, so adding 690116 would widen that
gap. BLS has not published the UCCs or the price series behind its home
internet term. `scripts/tabulate_ce_internet_uccs.py` records these figures and
the CE figures below in `ce_internet_ucc_tabulations_2019_2025.json`.

We count home internet as out-of-pocket spending in its own component, and none
of our imputed totals, imputed shares or imputed contributions includes it. We
price it with CPI-U series CUUR0000SEEE03, "Internet services and electronic
information providers", which `scripts/fetch_internet_cpi.py` pins with BLS's
API responses in `spm_calculator/data/bls/cpi_internet_receipt.json`. The
series joins the package CPI at internet's spending share among units with
children, as every other component does, and the other weights scale down in
proportion. We recompute each unit's price factor from the package CPI and
reprice its unchanged SU spending at the same factor.

BLS's thresholds draw on the same Interview quarters as ours, so if its home
internet term draws on UCC 690114, as the close match in every year suggests,
its series carries every shift in how the CE records that UCC. The share of
UCC 690114 records with cost flag F ("imputed or adjusted in some other way",
[PUMD Getting Started
Guide](https://www.bls.gov/cex/pumd-getting-started-guide.htm), Table 2)
rises from 25% in 2014Q4 to 41% in 2015Q1, and the share of units with
children reporting the UCC rises from 68–70% in 2014Q2–2015Q1 to 72–76% from
2015Q2 through 2017Q1. The 2019 thresholds' window spans both rises, and the
2020 window starts at the rise in reporting. In 2017Q2 the share of units
reporting the UCC drops for one quarter and recovers in 2017Q3, while the
mean among reporters steps up and stays higher; the share reporting cable
and satellite TV falls in the same quarter. BLS's list of CE [improvements
and protocol changes](https://www.bls.gov/cex/ce-improvements.htm) shows no
2017 change to the Interview's telephone, internet and cable or satellite TV
questions. But BLS's [2017 data quality
profile](https://www.bls.gov/cex/dqreport2017.pdf) (p. 12) reports a change
in processing. Beginning in 2017, BLS allocates combined bills for these
services across them by proportions from a pool of donors, where it
previously imputed them. The cost flags date the change to 2017Q2: among
UCC 690114 records, the share with flag F falls from 44% in 2017Q1 to none,
and the share with flag E, "allocated", rises from 25% to 65%. That change
likely causes the 2017Q2 break. The 2019–2021 thresholds, whose windows run
from 2014Q2–2019Q1 to 2016Q2–2021Q1, span that break, and the 2022
thresholds' window, 2017Q2–2022Q1, starts at it. In 2024 BLS revised the
Interview questions on cable, internet, residential and cellular phone
service and dropped the follow-up questions on bundled amounts ([improvements
list](https://www.bls.gov/cex/ce-improvements.htm)); the share reporting
690114 changes little across the revision.

### Where the amounts enter

Every component enters FCSUti. LIHEAP and rental assistance pay for
utilities and shelter, so they also enter SU, which sets the
tenure-specific part of each threshold,
`0.82 × (1.2 × FCSUti_E − SU_E + SU_Eh)`. The stage carries reference-year
amounts to the threshold year with the price factor the replication
applies to the same unit's out-of-pocket spending, and keeps the CPI
component weights of out-of-pocket spending, home internet included.

The stage never lowers any unit's FCSUti or SU, yet a single component
can still lower a tenure's threshold: added benefits reorder units and
change which of them land in the 47th–53rd percentile band. In 2025, we
estimate that rental assistance alone lowers the threshold for owners
without mortgages by 1.25%.

## Invariants

1. Imputed amounts are finite and nonnegative for every unit and
   component.
2. The stage never lowers any unit's FCSUti or SU.
3. An all-zero in-kind table reproduces the out-of-pocket thresholds,
   estimation diagnostics and normalized expenditures exactly, with home
   internet included. The default replication runs no in-kind or home
   internet code.
4. Imputation repeats exactly and does not depend on row order.
5. Units outside a component's universe get zero: school lunch needs a
   member aged 5–18, WIC needs the universe, a reference year before 2020
   and a state without complete EBT, broadband needs reference year 2022 or
   later, and rental assistance needs an assisted renter.
6. Growth factors exactly into price × real out-of-pocket × in-kind, and
   the additive contributions sum to total growth.
7. Every predictive mean matching pool holds min(k, n) distinct donors,
   the k nearest to the target by predicted value.
8. In-band component means reproduce every threshold, with and without
   benefits, and a mean over implicates reproduces the mean threshold.
9. BLS's published shares, thresholds and tenure distribution satisfy
   both identities in the [comparison with BLS components](#comparison-with-bls-components)
   in every year from 2019 to 2025.
10. Each threshold term's part of the gap to BLS sums to the whole gap, and
    the imputed and other terms' shares of growth beyond inflation sum to
    one.
11. Applying BLS's written shelter, utilities and food definitions lowers
    each unit's FCSUti by exactly the amounts they remove, and a second
    application changes nothing.
12. Replicate variances never fall below zero, vanish when every replicate
    equals the full sample, and stay the same when the estimate and its
    replicates shift by a common amount or the replicates change order.
13. Rubin's total variance never falls below the mean within-implicate
    variance or below (1 + 1/M) times the between-implicate variance, and the
    degrees of freedom never exceed the complete-data value.
14. With every replicate weight set to the full-sample weight, each replicate
    reproduces the full-sample thresholds exactly.
15. Band means reproduce every replicate's thresholds, with and without
    benefits.
16. Replicate estimates repeat exactly.
17. Zero home internet spending reproduces the package's out-of-pocket run
    exactly, and with no internet weight the composite price factor equals
    the package's. With every other series flat, the factor equals
    1 − w + w × r, where w is internet's CPI weight and r the ratio of
    CPI-U series CUUR0000SEEE03 between the two years.
18. Each unit's home internet cost equals the sum of its MTBI records for
    UCC 690114, and internet's CPI weight equals its spending share among
    units with children.
19. Each quarter's MTBI records reproduce every FMLI summary the item-level
    rules touch, for every unit, within half a cent; with every rule off, each
    rebuilt summary pair sums to FMLI's exactly.
20. Each MTBI record takes at most one removal reason, and each unit's
    threshold shelter (`SHELT` plus mortgage principal), utilities and food
    fall by exactly the dollars its removed records hold, apart from the
    food-at-home rule's change; telephone service never changes, and clothing
    rises only by the records an apparel rule names.
21. After the main run's rules, whose switches zero the summaries those
    definitions remove, applying BLS's written shelter, utilities and food
    definitions changes nothing.
22. The member-file sample with FMLI counts, codes 5 and 6 out and code 3 as
    an owner with a mortgage reproduces the replication's out-of-pocket run
    exactly, and its adults and children sum to each unit's size.

`tests/test_ce_bls_shares.py` checks invariants 8–11, with Hypothesis property
tests on synthetic data and direct checks on BLS's workbook, and fails when the
comparison's receipt no longer matches its code or a table below no longer
matches the receipt. On every real CE window, the comparison script stops
unless in-band component means reproduce every threshold with home internet,
with and without benefits. It also deflates every component with BLS's FCSUti
index and stops unless each unit's shelter, utilities and food fall by the
amounts the definitions remove, to within a millionth of a dollar. Only the
synthetic tests apply the definitions twice.

`tests/test_ce_inkind.py` checks invariants 1–7 on synthetic CE and CPS data:
Hypothesis property tests cover invariants 1, 2, 3, 6 and 7 (the last
against brute force, with tied predictions and targets beyond the donor
range), and fixture tests cover 4 and 5. It also checks rent paid against
UCC 210110 in the second quarters of 2015, 2019 and 2024 when those CE
bundles are cached, compares the USDA lunch formula with
the values Census assigned in 2018 and 2019 (the formula gives
\$626.35/\$554.75 against Census's \$627/\$555, and \$642.71/\$571.11 against
\$643/\$571), checks that the logit and Tobit recover known parameters,
and fails when `ce_inkind_replication_2019_2025.json` no longer matches the
code that produced it.

`tests/test_ce_internet.py` checks invariants 17 and 18 with Hypothesis
property tests and fixtures on synthetic data, and checks invariant 3 with
home internet included in a Hypothesis property test. It ties unit costs to the
MTBI records in 2017Q2, 2019Q1 and 2024Q3 when those CE bundles are cached,
and checks that replicates add home internet as the full-sample run does.

`tests/test_ce_detailed_items.py` and `tests/test_ce_item_sample.py` check
invariants 19–22 with Hypothesis property tests and fixtures on synthetic
records. On every real CE quarter, the item build stops unless its records
reproduce FMLI. For every window, the comparison script stops unless each
unit's shelter, utilities and food fall by exactly the dollars its removed
records hold, the item-level path with every rule off reproduces the `fcsuti`
run in every implicate, and its written-definition-plus-home-equity stage
differs from `fcsuti_bls_definition` only by each owner's UCC 250913 and each
unit's UCC 250914 utilities and by the unit's own reproduction residuals.

`tests/test_ce_replicates.py` checks invariants 12–15 with Hypothesis
property tests on synthetic data and invariant 16 on a fixture. It holds each
replicate to the stage's public functions run on the reweighted sample and
Rubin's rules to a separate implementation. It recomputes every standard error
in the [sampling uncertainty](#sampling-uncertainty) receipt from the
replicates the receipt stores, and it fails when the receipt no longer matches
its code or the page's tables no longer match the receipt.

## Results

All figures come from `ce_inkind_replication_2019_2025.json`, five implicates,
with CPI pinned to the package's `cpi_annual.json`, plus the home internet
series in `cpi_internet_receipt.json`, unless a section says otherwise. We
estimate thresholds on consumer units with children.

### Imputed amounts

Mean amount per consumer unit in the estimation sample, in threshold-year
dollars:

| Target | School lunch | WIC | LIHEAP | Broadband | Rental assistance | Total | Share with any |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2019 | 321 | 55 | 18 | 0 | 446 | 840 | 34.0% |
| 2020 | 344 | 47 | 18 | 0 | 443 | 852 | 34.7% |
| 2021 | 335 | 34 | 18 | 0 | 454 | 840 | 33.1% |
| 2022 | 424 | 25 | 22 | 0 | 485 | 956 | 36.3% |
| 2023 | 507 | 15 | 26 | 3 | 479 | 1,029 | 38.5% |
| 2024 | 550 | 6 | 26 | 7 | 504 | 1,094 | 39.8% |
| 2025 | 585 | 0 | 26 | 8 | 528 | 1,148 | 41.0% |

School lunch and rental assistance supply over 90% of the total in every
year. School lunch grows the most, from \$321 to \$585 a unit. Among CPS
households with school-age children, reported participation rises from
33% in reference year 2014 to 54% in 2021, then falls back to 49% in
2024, while the mean donor value per participating household rises from
\$989 (2014, USDA formula) to \$1,388 (2024, Census values).

The CE imputation tracks its CPS donors. Weighted participation, CE
imputed against CPS donors, by reference year:

| Component | 2014 | 2018 | 2021 | 2024 |
|---|---|---|---|---|
| School lunch (households with a member 5–18) | 34.3% / 33.2% | 38.3% / 37.2% | 54.8% / 53.7% | 47.9% / 48.6% |
| WIC (CPS: WIC universe; CE: also units with a child under 5) | 7.5% / 7.5% | 6.1% / 5.5% | 5.0% / 4.8% | 5.6% / 5.4% |
| LIHEAP (all) | 3.6% / 3.5% | 3.5% / 3.2% | 3.4% / 3.2% | 3.6% / 3.3% |
| Broadband (all) | — | — | — | 2.7% / 2.4% |

The WIC row counts every unit the model assigns to WIC, including units that
receive none because their reference year is 2020 or later or their state
had finished EBT.

Rental assistance comes from the CE itself: 12.7% of CE renters report
assistance in 2014 and 14.0% in 2024, with mean annual benefits of \$7,608
and \$12,210 per assisted unit.

### Levels: gap to BLS's corrected thresholds

Signed gap from BLS's corrected thresholds in percent, without home internet
or benefits → with home internet → with home internet and benefits:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | −1.12 → +0.39 → +3.62 | −1.67 → −0.03 → +2.54 | −1.00 → +2.48 → +4.95 |
| 2020 | −1.45 → +0.08 → +3.41 | −1.69 → +0.13 → +2.91 | −0.24 → +3.28 → +5.00 |
| 2021 | −1.36 → +0.63 → +3.74 | −1.55 → +0.32 → +2.82 | +0.78 → +2.59 → +5.70 |
| 2022 | −1.33 → +1.02 → +4.39 | −1.41 → +0.52 → +3.12 | +1.67 → +2.01 → +5.62 |
| 2023 | −1.07 → +0.74 → +3.69 | −2.05 → +0.05 → +2.78 | +0.72 → +3.41 → +7.07 |
| 2024 | −1.40 → +0.75 → +3.64 | −2.25 → −0.19 → +2.77 | +1.14 → +4.50 → +5.04 |
| 2025 | −2.77 → −0.90 → +2.18 | −1.79 → +0.14 → +2.56 | +0.11 → +4.12 → +6.38 |

The first figure in each cell comes from the [September 8
replication](current-ce-replication.md)'s thresholds, which our run without
home internet or benefits reproduces exactly. Each step's effect in percent of
the threshold before it (home internet / benefits), with the between-implicate
standard deviation of the threshold with home internet and benefits in
parentheses, in percent of that threshold:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | +1.53 / +3.22 (0.14) | +1.66 / +2.57 (0.08) | +3.51 / +2.42 (0.36) |
| 2020 | +1.55 / +3.33 (0.19) | +1.86 / +2.78 (0.18) | +3.52 / +1.67 (0.24) |
| 2021 | +2.02 / +3.09 (0.14) | +1.90 / +2.49 (0.13) | +1.80 / +3.03 (0.27) |
| 2022 | +2.38 / +3.33 (0.29) | +1.95 / +2.59 (0.21) | +0.34 / +3.53 (0.31) |
| 2023 | +1.83 / +2.93 (0.19) | +2.14 / +2.73 (0.09) | +2.67 / +3.54 (0.35) |
| 2024 | +2.18 / +2.87 (0.15) | +2.11 / +2.96 (0.10) | +3.32 / +0.52 (0.46) |
| 2025 | +1.92 / +3.11 (0.13) | +1.96 / +2.42 (0.17) | +4.00 / +2.17 (0.88) |

Without home internet or benefits, we estimate that the replication runs
1.07–2.77% below BLS for renters and 1.41–2.25% below for owners with mortgages
in every year, and that owners without mortgages sit above BLS in five of seven
years. We estimate that home internet raises thresholds by 1.53–2.38% for
renters, 1.66–2.14% for owners with mortgages and 0.34–4.00% for owners without
mortgages. Internet enters FCSUti but not SU, so if we held the band fixed,
each threshold would rise by about `0.82 × 1.2` times in-band home internet,
and the price factors with internet's CPI weight would move that rise slightly.
The rest comes from units entering and leaving the band, which moves each
tenure's in-band shelter and utilities. Owners without mortgages hold less than
a tenth of our band by weight, so their threshold's rise varies most across
years. With home internet, we estimate that renters land between 0.90% below
and 1.02% above BLS, owners with mortgages between 0.19% below and 0.52% above,
and owners without mortgages 2.01–4.50% above. In the band with home internet
and without benefits, we estimate that our home internet runs 1.00–1.04 times
BLS's in every year.

We estimate that imputed benefits then raise thresholds by 2.87–3.33% for
renters, 2.42–2.96% for owners with mortgages and 0.52–3.54% for owners
without, so every tenure lands above BLS in every year: renters by 2.18–4.39%,
owners with mortgages by 2.54–3.12% and owners without mortgages by 4.95–7.07%.
The replication's shelter and utilities hold more than BLS's papers describe,
and its other approximations (its CPI convention, the food allocation, the
percentile convention and sample policies) move levels too. In the [comparison
with BLS components](#comparison-with-bls-components), we split the gap by term
and rerun the replication under the summary-level definition runs
(`package_bls_definition` and `fcsuti_bls_definition`, which depart from Garner
and Munoz (2021, footnote 1) on clothing, restaurant alcohol from 2023Q2 and
non-primary-residence items in FMLI summaries), plus the item-level runs.

Component lifts, each component alone, in percent of the threshold with home
internet:

| Component | 2022 renter | 2022 with mortgage | 2022 without mortgage | 2025 renter | 2025 with mortgage | 2025 without mortgage |
|---|---:|---:|---:|---:|---:|---:|
| School lunch | +1.02 | +1.15 | +2.45 | +1.51 | +1.32 | +0.02 |
| WIC | +0.02 | +0.04 | +0.28 | +0.00 | +0.00 | +0.00 |
| LIHEAP | +0.10 | −0.01 | +0.14 | +0.02 | +0.02 | −0.11 |
| Broadband | +0.00 | +0.00 | +0.00 | −0.00 | +0.02 | +0.14 |
| Rental assistance | +2.25 | +1.07 | +1.78 | +2.23 | +1.26 | −1.25 |

For renters and owners with mortgages, we estimate that school lunch and rental
assistance alone add 86–120% of the stage's lift in both years. The components
interact through band composition, so they do not sum to the total: for owners
without mortgages, we estimate that the two add 120% of the lift in 2022 and
−57% in 2025, when rental assistance alone lowers that threshold by 1.25%.

### Growth, 2022 to 2025

Write `F(d, k, p)` for the threshold from the window of target year `d`,
with home internet and with the stage off (`k = 0`) or on (`k = 1`), in
prices of year `p`. Growth of the full replication factors exactly as

```text
F(2025,1,2025) / F(2022,1,2022) = price × real × in_kind
real    = [F(2025,0,2025) / F(2022,0,2022)] / price
in_kind = [F(2025,1,2025) / F(2025,0,2025)] / [F(2022,1,2022) / F(2022,0,2022)]
```

with `price` either BLS's FCSUti index ratio (146.712 / 128.478, +14.19%)
or the package CPI with home internet, `F(2022,0,2025) /
F(2022,0,2022)`. The in-kind factor does not depend on the price measure.
Additive contributions use the sequential split
`(price − 1) + price × (real − 1) + price × real × (in_kind − 1)`, which
sums to total growth. Real out-of-pocket spending includes home internet.

| Tenure | BLS corrected | Without home internet or benefits → with home internet → with home internet and benefits | Price | Real out-of-pocket | In-kind (implicate SD) |
|---|---:|---:|---:|---:|---:|
| BLS FCSUti index | | | | | |
| Renter | +22.15% | +20.37% → +19.82% → +19.56% | 14.19 | 5.63 | −0.26 (0.38) |
| Owner with mortgage | +21.61% | +21.15% → +21.15% → +20.96% | 14.19 | 6.96 | −0.19 (0.28) |
| Owner without mortgage | +20.63% | +18.79% → +23.12% → +21.50% | 14.19 | 8.93 | −1.62 (1.12) |
| Package composite CPI | | | | | |
| Renter | | | 12.99 | 6.84 | −0.26 (0.38) |
| Owner with mortgage | | | 13.09 | 8.07 | −0.19 (0.28) |
| Owner without mortgage | | | 13.27 | 9.85 | −1.62 (1.12) |

Contributions are percentage points of 2022–2025 growth. The implicate
standard deviation pairs implicates by index across the two windows.

CPI-U rose 10.01% over the same span (`cpi_annual.json`, 292.655 to
321.943). BLS's thresholds rose 10.6–12.1 points more than CPI-U. Without
home internet or benefits, we estimate that the replication reproduces 85% of
that excess for renters, 96% for owners with mortgages and 83% for owners
without. With home internet, we estimate that it reproduces 81%, 96% and 123%,
and with home internet and benefits, 79%, 94% and 108%.

We estimate that home internet changes the replication's 2022–2025 growth by
−0.54 points for renters, +0.01 for owners with mortgages and +4.33 for owners
without mortgages. We estimate that it adds 0.34% to that last threshold in
2022 and 4.00% in 2025, as units enter and leave the band.

We estimate that in-kind benefits then change growth by −0.3 points for
renters, −0.2 for owners with mortgages and −1.6 for owners without mortgages,
each within one standard error of zero with sampling and imputation uncertainty
combined ([standard errors of growth](#growth-from-2022-to-2025)). We estimate
that the lift itself moved little for renters and owners with mortgages, from
3.33% to 3.11% and from 2.59% to 2.42%, and fell from 3.53% to 2.17% for owners
without mortgages.

We estimate that mean imputed amounts across the estimation sample rose 20% in
threshold-year dollars (\$956 to \$1,148), in line with the 20–23% growth of
the thresholds with home internet, and that within the band that sets the
thresholds they rose 14%. We estimate that real out-of-pocket spending in the
CE, not in-kind benefits, carries the replication's growth beyond prices. With
home internet, we estimate that renters' growth trails BLS's by 2.32 points and
that imputed benefits widen that shortfall to 2.58.

We estimate that BLS's imputed amounts rise faster than ours and that, while we
hold each band fixed, the difference accounts for 1.49 of the renter
shortfall's 2.58 points ([comparison with BLS
components](#comparison-with-bls-components)). We estimate that the package CPI
rises 0.9–1.2 points less than BLS's FCSUti index, so with the package CPI
those points move from prices to real spending. We hold thresholds fixed for
this decomposition; when we rerun the replication with BLS's index as the
deflator, the thresholds themselves change.

### Year over year

In-kind contribution to each year's growth, in percentage points, with
the between-implicate standard deviation:

| Years | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019–2020 | +0.11 (0.15) | +0.20 (0.12) | −0.76 (0.35) |
| 2020–2021 | −0.24 (0.11) | −0.29 (0.07) | +1.37 (0.29) |
| 2021–2022 | +0.26 (0.17) | +0.10 (0.11) | +0.52 (0.56) |
| 2022–2023 | −0.43 (0.39) | +0.15 (0.22) | +0.01 (0.42) |
| 2023–2024 | −0.06 (0.19) | +0.24 (0.11) | −3.17 (0.42) |
| 2024–2025 | +0.24 (0.16) | −0.55 (0.17) | +1.71 (0.88) |

We estimate that the in-kind contribution to each year's growth runs from −3.2
to +1.7 points. Owners without mortgages swing most and carry the largest
implicate spread in every pair of years. They hold less than a
tenth of our band by weight (7.4% in 2025), so a few units entering or leaving
the band move their in-band shelter and utilities. We estimate that none of
these contributions reaches two standard errors once we combine sampling and
imputation uncertainty ([standard errors by year](#yearly-growth)).

### Deflating with BLS's FCSUti index

The replication carries each unit's spending to threshold-year dollars with a
composite of CPI-U series (food, apparel, shelter, fuels and utilities, and
telephone services, plus internet services in the runs with home internet),
weighted by the window's CE spending and applied by collection year. BLS
deflates with its FCSUti index, which it builds from CPI basic item-area
indexes. Its 2025 average imputes October, which BLS did not collect ([BLS 2025
thresholds](https://www.bls.gov/pir/spm/spm_thresholds_2025.htm)). A
sensitivity run replaces every component series, internet included, with BLS's
published FCSUti levels ([BLS
table](https://www.bls.gov/pir/spm/spm_chart_2025data.htm)), so each unit's
price factor becomes `I(T) / I(c)` for collection year `c`; the script checks
that factor for every collection year.

2022–2025 growth without home internet or benefits → with home internet →
with home internet and benefits:

| Tenure | BLS corrected | Package CPI | FCSUti index |
|---|---:|---:|---:|
| Renter | +22.15% | +20.37% → +19.82% → +19.56% | +21.48% → +21.11% → +20.69% |
| Owner with mortgage | +21.61% | +21.15% → +21.15% → +20.96% | +22.08% → +22.13% → +22.22% |
| Owner without mortgage | +20.63% | +18.79% → +23.12% → +21.50% | +20.81% → +22.99% → +21.84% |

Without home internet or benefits, we estimate that deflating with BLS's index
brings the replication's growth within 0.7 points of BLS's for every tenure
(−0.67, +0.47 and +0.18 points). With home internet, we estimate that deflating
with BLS's index instead of the package CPI raises growth by 1.3 points for
renters and 1.0 for owners with mortgages and lowers it by 0.1 for owners
without mortgages. We estimate that the replication's growth then trails BLS's
by 1.03 points for renters and exceeds it by 0.51 for owners with mortgages and
2.36 for owners without, and that it reproduces 91%, 104% and 122% of BLS's
growth above CPI-U. With home internet and benefits, we estimate that renters
fall 1.46 points short and that owners run 0.61 and 1.20 points ahead.

The stage's change in 2022–2025 growth with each deflator, in percentage
points, with the between-implicate standard deviation:

| Tenure | Package CPI | FCSUti index |
|---|---:|---:|
| Renter | −0.26 (0.38) | −0.43 (0.38) |
| Owner with mortgage | −0.19 (0.28) | +0.09 (0.34) |
| Owner without mortgage | −1.62 (1.12) | −1.16 (0.80) |

We estimate that owners without mortgages' change reaches 1.4–1.5 times the
implicates' spread across the two deflators and that renters' reaches 1.1 times
with BLS's index; the other changes stay within it. With sampling and
imputation uncertainty combined, we estimate that all six lie within one
standard error of zero ([standard errors of
growth](#growth-from-2022-to-2025)).

Signed gap from BLS's corrected thresholds in percent with FCSUti
deflation, without home internet or benefits → with home internet → with
home internet and benefits:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | −0.76 → +0.80 → +4.09 | −1.35 → +0.39 → +2.97 | −0.54 → +2.84 → +5.67 |
| 2020 | −1.16 → +0.61 → +3.79 | −1.31 → +0.47 → +3.34 | +0.23 → +3.65 → +5.61 |
| 2021 | −1.34 → +0.66 → +3.79 | −1.55 → +0.53 → +2.86 | +0.48 → +2.58 → +5.96 |
| 2022 | −1.63 → +0.72 → +4.23 | −1.67 → +0.36 → +2.87 | +1.00 → +2.59 → +5.52 |
| 2023 | −1.10 → +0.91 → +3.85 | −2.10 → +0.09 → +2.91 | +0.65 → +3.50 → +7.06 |
| 2024 | −0.96 → +1.19 → +4.07 | −1.99 → +0.20 → +3.23 | +1.29 → +5.18 → +5.58 |
| 2025 | −2.16 → −0.14 → +2.99 | −1.29 → +0.78 → +3.38 | +1.15 → +4.60 → +6.57 |

With home internet, we estimate that out-of-pocket levels move by −0.30% to
+0.77% against the package-CPI run and that imputed benefits carry every
tenure above BLS in every year. The run shows how much the deflator matters, not how BLS deflates: it
keeps the replication's annual price factors by collection year.

## Comparison with BLS components

BLS computes each component's share of each threshold from the components'
values within the percentile band and publishes the shares
([shares workbook](https://www.bls.gov/pir/spm/spm_shares.xlsx)). It also
publishes each tenure's weighted share of the consumer units with children in
that band
([thresholds workbook](https://www.bls.gov/pir/spm/spm_thresholds.xlsx),
footnote 3). From those two files we compute BLS's in-band dollars. With
`F = C + SU`, where `C` sums the components every tenure shares, a threshold
`T_h = 0.82 × (1.2 × F − SU + SU_h)` rearranges to:

```text
T_h / 0.82 = C + SU_h + 0.2 × F
F          = C + Σ_h P_h × SU_h
```

A share times `T_h / 0.82` gives a component's dollars, and BLS's "Other"
share gives `0.2 × F`. With `P_h` as the tenure's share of the band, BLS's
published values satisfy both identities within \$0.00001 in every year from
2019 to 2025. We compute the same means for the replication's band with
`spm_calculator/ce_bls_shares.py`, and they reproduce every threshold.

We split each threshold into terms in two ways, and both sum to the threshold.
Under Other spread, we give each component its part of the 1.2 multiplier:
`0.82 × 1.2 × c` for a component every tenure shares, and `0.82 × (c_h + 0.2 ×
c)` for shelter, utilities, rental assistance and LIHEAP. Each term then gives
what the threshold would lose without its component if the band stayed the
same. Under Other separate, we keep `0.82 × 0.2 × F` as its own term, as BLS's
workbook does in its "Other Share" row, and enter each component at `0.82 × c`,
or at `0.82 × c_h` for shelter, utilities, rental assistance, LIHEAP and
broadband. Home internet takes the internet total less the tenure's broadband.
Each separate term over its threshold then gives the component's share as BLS
publishes it, except home internet in 2023 and 2024. In those years BLS's
component shares sum to one plus the broadband share, so we take its "OOP
Internet" row to include broadband. Within one billionth in every year from
2019 to 2025, BLS's terms reproduce every other published component share, and
its 2023 and 2024 home internet terms match "OOP Internet" less broadband.
Removing imputed terms from growth also removes their parts of `0.2 × F`, so
the figures that remove those terms use Other spread.

All figures in this section come from
`ce_inkind_bls_components_2019_2025.json`, in threshold-year dollars for two
adults and two children. Unless a table says otherwise, ours come from the run
with home internet and benefits and use the package CPI.

### Imputed amounts in the band

Mean per consumer unit in the 47th–53rd percentile band, our estimate / BLS's.
Rental assistance averages over all renters in the band, assisted or not.

| Target | All imputed benefits | Rental assistance per renter | School lunch |
|---|---:|---:|---:|
| 2019 | \$918 / \$705 | \$1,181 / \$630 | \$314 / \$371 |
| 2020 | \$912 / \$742 | \$1,167 / \$633 | \$332 / \$402 |
| 2021 | \$901 / \$764 | \$1,225 / \$712 | \$327 / \$407 |
| 2022 | \$1,029 / \$855 | \$1,347 / \$738 | \$413 / \$500 |
| 2023 | \$1,009 / \$927 | \$1,223 / \$772 | \$476 / \$596 |
| 2024 | \$1,063 / \$1,049 | \$1,277 / \$940 | \$513 / \$664 |
| 2025 | \$1,170 / \$1,257 | \$1,448 / \$1,243 | \$563 / \$742 |

We estimate that our rental assistance per renter exceeds BLS's by 17–87% in
every year, that our school lunch trails BLS's by 15–24% and that our total
exceeds BLS's by 9–30% through 2023 and by 1% in 2024, then trails it by 7% in
2025. We estimate that between-implicate standard deviations reach \$187 for
rental assistance per renter and \$21 for school lunch.

Each tenure's share of the band in percent, ours / BLS's:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | 44.8 / 43.4 | 47.6 / 47.4 | 7.6 / 9.2 |
| 2020 | 43.9 / 44.3 | 48.2 / 46.8 | 7.9 / 8.9 |
| 2021 | 42.5 / 43.1 | 49.5 / 48.1 | 7.9 / 8.8 |
| 2022 | 42.4 / 41.5 | 49.4 / 50.3 | 8.2 / 8.1 |
| 2023 | 40.0 / 38.1 | 51.9 / 52.0 | 8.0 / 9.9 |
| 2024 | 40.0 / 37.2 | 51.9 / 52.7 | 8.1 / 10.0 |
| 2025 | 39.5 / 38.7 | 53.2 / 51.0 | 7.4 / 10.2 |

Our band's share of owners without mortgages trails BLS's in every year but
2022, by up to 2.9 points.

### The level gap, term by term

Each term's part of the gap in percentage points of BLS's threshold, lowest to
highest over 2019–2025, with Other spread:

| Term | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| Imputed benefits | +0.05 to +1.57 | −0.38 to −0.01 | −0.57 to −0.03 |
| Shelter | +2.46 to +4.07 | +2.47 to +3.49 | +4.86 to +8.13 |
| Home internet | −0.02 to +0.07 | −0.02 to +0.07 | −0.03 to +0.08 |
| Utilities | −0.33 to +0.24 | +0.05 to +0.47 | −0.58 to +0.71 |
| Food | −0.23 to +0.47 | −0.23 to +0.48 | −0.28 to +0.57 |
| Clothing | −0.89 to −0.23 | −0.88 to −0.23 | −1.05 to −0.27 |
| Telephone | −0.08 to +0.23 | −0.08 to +0.23 | −0.10 to +0.28 |

We estimate that our shelter term adds 2.46–8.13 points in every tenure and
year and supplies at least 59% of each gap. We estimate that imputed benefits
lower owners' gaps in every year, because our school lunch trails BLS's, and
add 0.05–1.57 points to the renter gap, because our rental assistance per
renter exceeds BLS's. We estimate that our clothing term trails BLS's by
0.23–1.05 points, and that food, telephone and utilities stay within 0.72
points. For BLS's home internet, we use the workbook's internet row with equal
dollars across tenures, since that row balances the second identity, and
subtract the band's mean broadband subsidy. For ours, we use the band's mean
UCC 690114 spending; we estimate that it runs 0.99–1.03 times BLS's and that
the home internet term stays within 0.08 points of BLS's. Under Other separate,
broadband takes each tenure's own mean, and each side's home internet term
takes the tenure's broadband difference from the band mean, so the terms still
sum to the threshold. That difference is zero through the 2022 thresholds and
at most \$7.94 for BLS, for renters in 2025; we estimate that ours peaks at
\$5.14, also for renters in 2025. Our home internet term supplies 1.78–2.44% of
our thresholds with Other spread and 1.49–2.04% with Other separate; BLS's
supplies 1.85–2.55% and 1.54–2.12% of its thresholds.

With Other separate, the food, clothing, telephone, school lunch and WIC
terms fall by a sixth, as does the sum of the home internet and broadband
terms. The shelter, utilities, rental assistance and LIHEAP terms lose their
parts of `0.2 × F`. The Other term gathers every component's part of
`0.2 × F`; we estimate that it adds 0.51–0.75 points to the gap:

| Term | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| Imputed benefits | +0.08 to +1.45 | −0.35 to −0.13 | −0.53 to −0.17 |
| Shelter | +1.84 to +3.36 | +1.94 to +2.79 | +4.31 to +7.38 |
| Home internet | −0.02 to +0.05 | −0.02 to +0.06 | −0.02 to +0.07 |
| Utilities | −0.30 to +0.20 | +0.09 to +0.42 | −0.54 to +0.64 |
| Food | −0.19 to +0.40 | −0.20 to +0.40 | −0.24 to +0.47 |
| Clothing | −0.74 to −0.19 | −0.73 to −0.19 | −0.87 to −0.23 |
| Telephone | −0.07 to +0.19 | −0.07 to +0.19 | −0.08 to +0.23 |
| Other (0.2 × FCSUti) | +0.51 to +0.63 | +0.52 to +0.63 | +0.62 to +0.75 |

We estimate that our shelter term then adds 1.84–7.38 points, and imputed
benefits add 0.08–1.45 points to the renter gap.

### BLS's written shelter, utilities and food definitions

BLS's papers define shelter, utilities and food more narrowly than the CE
summaries the replication reads. [Garner and Munoz (2021)](https://www.bls.gov/pir/spm/garner_spm_choices_03_15_21.pdf)
restrict shelter to the primary residence, and leave rent as pay out of
renters' shelter and meals as pay out of food. They count owners' utilities for
the primary residence only and renters' utilities for every property except
rented vacation homes. The CE's `SHELT` also holds other lodging (vacation
homes, housing while attending school and lodging on out-of-town trips) and
rent as pay. Its `UTIL` also holds utilities for owned and rented vacation
homes, and
its `FOOD` holds meals as pay
([CE glossary](https://www.bls.gov/cex/csxgloss.htm),
[PUMD dictionary](https://www.bls.gov/cex/pumd/ce-pumd-interview-diary-dictionary.xlsx)).
The replication adds vacation-home mortgage principal to shelter as well. Slide
40 of Garner's [*Changes under Consideration for 2021:
Thresholds*](https://www.bls.gov/pir/spm/Garner_Brookings_Changs_10_14_20.pdf)
(Brookings Expert Meeting, revised October 14, 2020) also leaves out home-equity
loans and lines of credit, whose interest (UCCs 220313 and 880110) `SHELT` holds
and whose principal (UCCs 830203 and 880120) the replication adds. BLS has not
published the code behind its current thresholds, so its practice may differ
from these sources.

These runs depart from Garner and Munoz's (2021) footnote 1 in three ways:

- Their clothing is FMLI's apparel summary, which is narrower than the
  footnote's ([detailed
  records](#food-shelter-and-utilities-from-detailed-records) says how, and what
  the difference moves).
- From 2023Q2 their food away from home holds restaurant alcohol (UCC 790400),
  which the footnote leaves out and the files don't separate.
- FMLI's summaries carry no property code, so these runs keep whatever shelter
  the summaries hold on former homes, other rented units and land or business
  property. They also keep whatever utilities owners report for such property,
  under the renters' UCCs (suffix 1) or as vacation-home coal, wood and other
  fuels (renters' 250914 stays too). The footnote restricts shelter and owners'
  utilities to the primary residence. Reading the records as another property's
  is ours, and the item-level runs below remove them.

In-band shelter per unit of each tenure, ours less BLS's, with the amounts these
sources leave out in parentheses (other lodging, vacation-home principal, rent
as pay, and home-equity principal and interest), and in-band home internet per
unit, ours / BLS's:

| Target | Renter | Owner with mortgage | Owner without mortgage | Home internet, ours / BLS |
|---|---:|---:|---:|---:|
| 2019 | \$769 (\$438) | \$860 (\$539) | \$1,500 (\$1,525) | \$543 / \$547 |
| 2020 | \$769 (\$471) | \$999 (\$570) | \$1,414 (\$1,656) | \$612 / \$598 |
| 2021 | \$852 (\$470) | \$875 (\$538) | \$1,899 (\$1,391) | \$650 / \$656 |
| 2022 | \$904 (\$431) | \$913 (\$681) | \$1,497 (\$1,104) | \$737 / \$718 |
| 2023 | \$962 (\$408) | \$875 (\$747) | \$2,306 (\$957) | \$812 / \$787 |
| 2024 | \$1,609 (\$418) | \$1,335 (\$815) | \$2,276 (\$1,502) | \$858 / \$852 |
| 2025 | \$935 (\$423) | \$1,337 (\$893) | \$3,088 (\$1,852) | \$869 / \$878 |

We estimate that those five amounts make up
26–117% of the shelter excess (exceeding the excess for owners without
mortgages in 2019 and 2020) and other lodging alone 16–87%, and that meals as
pay add \$17–\$31 to in-band food.

`apply_bls_paper_definition` removes those five amounts, meals as pay and
vacation-home utilities from the raw FMLI columns before the replication adds
home internet and builds its CPI weights, price factors and bands. FMLI has no
home-equity summary, so `read_home_equity` sums each unit's MTBI records for the
four UCCs and stops unless the records behind `EMRTPNO` and `MRTINT` reproduce
those summaries for every unit within a cent. FMLI summarizes utilities for owned vacation
homes in `UTILOWN` and for rented ones in `UTILRNT`, so the function removes
both from owners' utilities and only `UTILRNT` from renters'. Those summaries
leave out coal, wood and other fuels for vacation homes (UCCs 250913 and
250914), so those fuels stay in `UTIL`. In our band, we estimate that the
removed vacation-home utilities average \$6–\$79 per owner without a mortgage,
\$7–\$19 per owner with one and \$0–\$6 per renter.

Signed gap from BLS's corrected thresholds in percent under these definitions,
with home internet → with home internet and benefits:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | −1.53 → +1.22 | −2.63 → +0.12 | −2.68 → +0.82 |
| 2020 | −1.79 → +1.04 | −2.11 → +0.14 | −3.12 → +1.61 |
| 2021 | −1.72 → +1.37 | −1.61 → +0.43 | −1.23 → +0.61 |
| 2022 | −1.08 → +2.07 | −1.88 → +0.81 | −2.10 → +1.44 |
| 2023 | −1.46 → +1.76 | −2.13 → +0.49 | −0.98 → +2.76 |
| 2024 | −1.26 → +1.79 | −2.75 → −0.07 | −1.74 → +1.54 |
| 2025 | −2.41 → +0.36 | −2.93 → +0.02 | −0.18 → −0.37 |

With BLS's FCSUti index as the deflator:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | −1.10 → +1.82 | −1.94 → +0.77 | −2.02 → +1.12 |
| 2020 | −1.41 → +1.46 | −1.71 → +0.75 | −1.45 → +1.81 |
| 2021 | −1.47 → +1.50 | −1.60 → +0.54 | −1.29 → +0.96 |
| 2022 | −1.25 → +1.83 | −2.10 → +0.53 | −2.14 → +1.55 |
| 2023 | −1.34 → +1.88 | −1.99 → +0.64 | −0.58 → +2.76 |
| 2024 | −0.59 → +2.34 | −2.27 → +0.45 | −1.73 → +1.78 |
| 2025 | −1.67 → +1.18 | −2.12 → +0.74 | +0.26 → +0.71 |

Under these definitions, we estimate that the replication with home internet
trails BLS in all 21 tenure-years with the package CPI, by 0.18–3.12%. We
estimate that imputed benefits lift 19 of the 21 above BLS (leaving owners with
mortgages in 2024 at −0.07% and owners without mortgages in 2025 at −0.37%),
put 11 of the 21 within 1% of BLS, and lower the mean absolute gap from 1.87 to
0.99%. Under the replication's own definitions, we estimate that they raise it
from 1.35 to 4.00%, and with BLS's index and BLS's written shelter, utilities
and food definitions, they lift all 21 above BLS (+0.45 to +2.76%, 9 within 1%)
and lower the mean absolute gap from 1.53 to 1.29%.

Each term's part of the gap under these definitions, in percentage points of
BLS's threshold, with Other spread:

| Term | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| Imputed benefits | −0.33 to +1.37 | −0.42 to +0.00 | −0.61 to −0.01 |
| Shelter | +0.62 to +2.36 | +0.25 to +1.25 | +1.63 to +2.87 |
| Home internet | −0.06 to +0.05 | −0.06 to +0.05 | −0.07 to +0.06 |
| Utilities | −0.30 to +0.17 | −0.01 to +0.25 | −0.75 to +0.29 |
| Food | −0.45 to +0.49 | −0.45 to +0.49 | −0.54 to +0.60 |
| Clothing | −0.89 to −0.20 | −0.89 to −0.20 | −1.05 to −0.24 |
| Telephone | −0.14 to +0.26 | −0.14 to +0.27 | −0.16 to +0.32 |

Under these definitions, we estimate that the shelter term's part of the gap
falls by 42–90%, 63% on average, and that the shelter term still adds 0.25–2.87
points. The item-level runs below measure how much of the rest the property
codes remove.

The same terms with Other separate:

| Term | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| Imputed benefits | −0.28 to +1.26 | −0.35 to −0.10 | −0.55 to −0.13 |
| Shelter | +0.48 to +2.05 | +0.11 to +0.95 | +1.42 to +2.64 |
| Home internet | −0.05 to +0.04 | −0.05 to +0.05 | −0.06 to +0.06 |
| Utilities | −0.26 to +0.13 | +0.00 to +0.21 | −0.73 to +0.29 |
| Food | −0.37 to +0.41 | −0.37 to +0.41 | −0.45 to +0.50 |
| Clothing | −0.74 to −0.17 | −0.74 to −0.17 | −0.88 to −0.20 |
| Telephone | −0.11 to +0.22 | −0.11 to +0.22 | −0.14 to +0.26 |
| Other (0.2 × FCSUti) | +0.10 to +0.25 | +0.10 to +0.25 | +0.12 to +0.30 |

### Food, shelter and utilities from detailed records

The written-definition runs subtract FMLI summaries, and their clothing is
narrower than Garner and Munoz's (2021) footnote 1. The item-level runs,
`fcsuti_item_level` (the main run, with BLS's FCSUti index) and
`package_item_level` (with the package CPI), rebuild food, shelter and
utilities from each unit's MTBI expenditure records
(`spm_calculator/ce_detailed_items.py`) and estimate on a sample built from
the member file (`spm_calculator/ce_item_sample.py`). Several of their rules
and the sample are our readings or assumptions, marked below.

**Reproduction first.** Before any rule runs, each quarter's MTBI records must
reproduce every FMLI summary the rules touch (food at home and away, meals
and rent as pay, mortgage interest, property taxes, maintenance, rent, other
lodging, both principal summaries, each utility and the vacation utility
memos, and their composites) for every unit within half a cent. The UCC sets
start from the
[CE PUMD dictionary](https://www.bls.gov/cex/pumd/ce-pumd-interview-diary-dictionary.xlsx)'s
formulas and follow what the files show, in three vintages (the dictionary's
formulas for food away from home, other lodging, maintenance, rent, and water and
public services carry none of these changes): from 2023Q2, food
away from home adds UCCs 190905 and 790400 and drops 190901, 790410 and
790430, and other lodging drops 220212, 240313 and 240323 and adds 320626;
from 2024Q2, `GROCER` (790210 + 190904) replaces `FOOD`, maintenance drops
230142 and adds 230143, rent drops 230141 and adds 230144, and water and
public services add 270906 and 270907. Every unit in all 44 quarters from
2014Q2 to 2025Q1 reproduces, and a quarter outside that span stops the run,
since its sets are unchecked. The check compares sums, so it can't show a UCC
the sets miss whose records net to zero in every unit, or one no FMLI summary
sums.

**Property codes.** For the UCCs in the reproduction sets above (`LEAF_UCCS`
in `spm_calculator/ce_detailed_items.py`), in the sections we read, the MTBI
record names its expenditure section and the section's EXPN file says
which property the outlay was for. The join covers the rent
section's `SAMP_UN` flag, which separates the rented quarters the CE
interviewed (Part A) from other rented units (Part B), the utility section's
property (`WHATPROP`), the owned-property sections' property codes (`OWNY*`:
current home, former home, vacation home, land, business property), and the
repair and insurance sections' property numbers, which take the code of the
owned property they name. Every record of those UCCs in these sections links
to its EXPN row in every quarter. The loader stops on such a record that fails
to link, a property number that isn't a whole number from 01 up (numbers above
the dictionary's 06 are allowed), any other code outside the dictionary, or a
shelter or utility record from a section we have yet to
tabulate. Shelter and utility records from the other sections (such as trips,
home supplies and the 2024Q2 housing section) carry no property code we read, so
only the UCC rules reach them; the receipt reports their records and dollars
(`shelter_and_utility_records_outside_expn_sections`). Garner and
Munoz (2021, footnote 1) restrict shelter and owners' utilities to the
primary residence, and slide 40 of Garner's
[*Changes under Consideration for 2021:
Thresholds*](https://www.bls.gov/pir/spm/Garner_Brookings_Changs_10_14_20.pdf)
(Brookings Expert Meeting, revised October 14, 2020) lists "Shelter and
utilities for primary residence only". We count shelter and utilities for the
current residence only, using the CE's property codes; that mapping is our
reading. Two further assumptions of ours: a record whose property reference
names no property we can class keeps its outlay against the property-code rules
(the receipt reports its kept dollars, and `unresolved_property_dropped` removes
it with other property); and an insurance policy covering several properties
takes the class of the most current one it names, in the order current home,
former home, vacation home, land or business property
(`insurance_least_current` reverses the order).

**Rules.** Each record takes at most one reason to leave out, in this order:

| Rule | Records | Basis |
|---|---|---|
| Meals and rent as pay | UCCs 800700 and 800710 | [Garner and Munoz (2021)](https://www.bls.gov/pir/spm/garner_spm_choices_03_15_21.pdf); Garner (2020), slide 40 |
| Other lodging | Trip lodging and school housing, UCCs 210210 and 210310 | Garner and Munoz (2021): primary residence only; Garner (2020), slide 40 |
| Vacation homes | The rest of `OTHLOD`, vacation principal, owned and rented vacation utilities (UCC suffixes 3 and 4, 250913 and 250914 included), and shelter and utility records coded as a vacation home, except rent-free units' utility-section records coded as a rented vacation property (our assumption, below) | Garner and Munoz (2021), footnote 1; Garner (2020), slide 40 |
| Home equity | UCCs 220313, 880110, 830203 and 880120 | Garner (2020), slide 40 |
| Cross-tenure | Owners' rent UCCs and renter utilities (suffix 1); renters' owned-home UCCs, owned-home principal and owned-home utilities (suffix 2) | Our reading |
| Former home | Records coded as a home the unit left in the reference period | Our reading |
| Other property | Another rented unit, a property neither owned nor rented, land or business property, except rent-free units' utility-section records coded 43 and repair records coded 99 (our assumption, below) | Our reading |

A record coded as the current home keeps its outlay against the vacation,
cross-tenure, former-home and other-property rules, never against the first
two or home equity. Property codes enter the vacation, former-home and
other-property rules for shelter and utility records only; we assume any
other record keeps its outlay whatever property it names. Turning the
current-residence rule off drops every use of the property codes for codes
1–4: no record leaves for its code, and none keeps its outlay as the current
home, so the UCC rules alone apply. Cross-tenure rules key on `CUTENURE` and
never apply to rent-free units (code 5). Every tenure keeps the four shelter and
utility UCCs new in the 2024Q2 housing section (230143, 230144, 270906 and
270907), which carry no property code, our assumption; the receipt reports their
dollars, and
`no_property_code_cross_tenure` applies the cross-tenure rule to them. That
moves no record in the 2024Q2–2025Q1 files: owners alone carry 230143 (in
`MRPINS`) and 270907 ("Septic tank cleaning (owner)" in the CE's 2024 Interview
groupings), renters and rent-free units alone carry 230144 (in `RNTXRP`), and
renters alone carry 270906 ("Septic tank cleaning (renter)"). The section's other
shelter and utility records (UCCs 230114 and 230150) carry no property code
either, and follow the UCC and cross-tenure rules.

**Rent-free units' property codes.** Most of rent-free units' utility records
carry one of two CE codes: "Rented Vacation Property" (`WHATPROP` 42) and
"Property not owned or rented by CU" (43; `CRMPROPI` 99 on repairs). We assume
both are the unit's own home, so its utility-section records at either, and its
repair and maintenance records at 99, count as its current home, with the
current-residence rule on or off. Code 40 ("Rented sample unit") and the number
of a property the unit owns as its current home count too, as they do for every
unit, and a record with a blank code and a suffix-4 UCC leaves as a vacation
home's. Counting 42 departs from that code's label and, for utilities,
from the CE's titles for the UCCs those records carry ("rented vacation"). The
[2015 questionnaire](https://www.bls.gov/cex/capi/2015/csxsection4d.htm) lists
both as answers to "Which property was the bill for?", and neither it nor the CE
dictionary says which one a unit that neither owns nor rents gives its own home.
Some of the records coded 42 may be real vacation homes.

FMLI holds 242,295 unit-quarters in 2014Q2–2025Q1 (unweighted, with or without
children): 237,938 owners and renters, 3,528 rent-free units and 829 in student
housing. MTBI utility records, telephone aside, exist for 2,282 of the rent-free
ones. Of the 8,502 utility records coded 42, rent-free units hold 4,325. A utility
record coded 42 appears in 710 of the 3,528 rent-free unit-quarters (201 in
1,000), against 816 of the 237,938 owners' and renters' (3 in 1,000). Of the 710,
650 report no utility coded 43 or 40 ("Rented sample unit"), 57 report one coded
43 and 3 report one coded 40. The components receipt holds these counts
(`item_level.utility_code_42_counts`). `rent_free_vacation_code_dropped` drops every
rent-free unit's utility-section records coded 42, as the code's label reads, and `rent_free_unowned_code_dropped` treats 43 and 99
as another property. Both keep rent-free units in the sample.

**Renters' utilities.** Garner and Munoz (2021, footnote 1) count renters'
utilities for any property but a rented vacation home, and
`renter_utilities="garner2021"` keeps them that way. The main run counts
renters' utilities for the current residence only, as owners'
(`renter_utilities="current_only"`). That is our reading and departs from that
footnote; Garner (2020), slide 40, lists "Shelter and utilities for primary
residence only". The property-code rules
apply to them, and so do the cross-tenure rule (owned-home utilities,
suffix 2) and the vacation rule for owned vacation homes (suffix 3). The
receipt reports the effect of `garner2021`.

**Food at home.** BLS's [SPM methods page](https://www.bls.gov/pir/spmhome.htm)
says the CE Interview has asked about food and nonfood groceries combined
since April 2023 and, for its 2024 and 2025 thresholds, derives food at home
as 80% of UCC 790210, total grocery purchases; it names neither UCC 190904
nor which quarters' files the rule covers. The CE dictionary documents
`FDHOME = SUM(190904, 790240)` for 2023Q2–2024Q1 alongside the
[2023 CE erratum](https://www.bls.gov/cex/pumd/errata/errata-2023.htm)
(September 25, 2024), which allocates 80% of 790210 to 790240 in those four
quarters, and `GROCER = SUM(190904, 790210)` from 2024Q1. In the 2023Q2–2024Q1 MTBI files, each unit's UCC 790240 equals
80% of its 790210 within half a cent, and FMLI's food at home sums 790240
and UCC 190904, food prepared by the unit on trips; the loader stops if any
unit's 790240 misses 80% of its 790210 by more (the receipt's
`grocery_allocation_check`). The main run keeps FMLI's food at home through
2024Q1 and writes 80% of 790210 plus 190904 on 2024Q2 and later files, so
every file from 2023Q2 takes that rule. Carrying 190904 at full value past
2024Q1 and keeping FMLI's food at home before 2023Q2 are our assumptions;
before 2023Q2, 790240 holds the usual weekly food-at-home answer. The
`food_no_190904` variant drops 190904 from 2023Q2, and `food_all_quarters`
applies 80% of 790210 plus 190904 in every quarter.

**Clothing.** Every run but the two clothing alternatives takes clothing from
FMLI's apparel summary (`APPAR`), which the item-level build leaves alone. That is our assumption, and it departs
from Garner and Munoz (2021, footnote 1), who count "all the goods and services
identified as 'apparel' by the CE Division" and name jewelry, shoe repair,
apparel laundry and dry cleaning, and clothing storage; they name no variable or
UCC. The CE's [Interview groupings](https://www.bls.gov/cex/pumd/stubs.zip) list
the UCCs under "Apparel and services" for each collection year through 2024, and
`APPAR` leaves some of them out in every quarter from 2014Q2 to 2025Q1 (we read
2025Q1 with the 2024 groupings, the latest the CE publishes):

- Through 2021Q1, it leaves out UCCs 360420, 370125 and 380315 (men's, boys' and
  women's shirts and sweaters), which the 2014–2021 groupings list.
- From 2021Q2, it sums UCCs 720110, 720210 and 720310 alone (the CE dictionary
  dates that formula to 2022Q2). It leaves out the ten UCCs the groupings list
  under "Other apparel products and services" (420115, 430110, 430120, 440110,
  440120, 440130, 440140, 440150, 440210 and 440900), and men's suits (360110).
  The CE dictionary ends 360110 at 2021Q1, the 2021 groupings list it with no end
  quarter, and the 2022–2024 groupings don't list it; MTBI carries it through
  2025Q1.

The loader stops unless each unit's `APPAR` equals its records for the quarter's
other listed UCCs, so adding these counts no dollar twice. Through 2021Q1 it also
stops unless each unit's `OTHAPL`, FMLI's other-apparel summary, equals its
records for the ten. `apparel_groupings`
adds all of them, 360110 included, and `apparel_ten_codes` adds the ten alone, so
it moves nothing in the 2019–2021 thresholds. We report both against the main run
and against `fcsuti_bls_definition`, whose clothing is `APPAR` too. We add 420115
(sewing materials, "includes household items" in its title) because the groupings
list it; footnote 1 doesn't name it. Five of slide 40's eight "additional
refinements" (watches, jewelry, watch and jewelry repair, clothing rental and
clothing storage) are among the ten. `APPAR`'s own formula leaves them out from
2021Q2. No rule of ours applies the slide's refinements, and no public BLS source
we found says BLS adopted them.

**Restaurant alcohol.** Garner and Munoz (2021, footnote 1) count no alcoholic
beverages. From 2023Q2, the Interview asks about dining out with alcohol included
(UCC 790400) and carries no separate amount, so food away from home includes
restaurant alcohol in 4 of the 20 quarters of the 2024 thresholds and 8 of the
2025 thresholds. No run measures the effect.

**Sample.** We assume member roles set the adult and child counts: reference
persons, spouses and unmarried partners count as adults at any age, every
other member under 18 counts as a child, and a member with no age counts as
an adult. Only a member whose age is under 18 can count as a child, as in
the CE dictionary's `PERSLT18` (`AGE < 18`), which also counts a reference
person, spouse or partner under 18. We assume the estimation sample includes
rent-free units, as owners without mortgages for the tenure means, the group
that holds them in Census's SPM tables ("Owner/no mortgage/rent free";
[*Poverty in the United States:
2025*](https://www.census.gov/library/publications/2026/demo/p60-290.html),
Table 4). Student housing stays out, as [Schild (2023, "Decoding the Surge in
the 2022 SPM
Threshold")](https://www.bls.gov/pir/journal/2021_2022_spm_analysis.pdf)
documents for BLS's thresholds; the same passage also leaves rent-free units
out, which we keep in, and the receipt reports the effect. Code 3 stays out too, and no unit in the 2014Q2–2025Q1 files
reports it (the receipt's `member_roles` counts it in each window, with and
without children). With FMLI counts, codes 5 and 6 out and code 3 as an owner
with a mortgage, the sample builder reproduces the replication's sample
exactly.

**Checks.** The build writes each kept total to the summary's this-quarter
column, so with every rule off each pair sums to FMLI's exactly. Each rule's
switch also zeroes the summaries `apply_bls_paper_definition` removes (`UTIL`
holds the vacation utilities a rent-free unit keeps), so that function changes
nothing after the main run's rules. For each window, the comparison script stops
unless:

- with the main run's sample held fixed, each unit's shelter, utilities and
  food fall by exactly the dollars its removed records hold, summed from the
  records (food also moves by the food-at-home rule), its clothing, telephone and
  home internet do not move, and its home-equity records alone equal what `read_home_equity` reads;
- under each clothing alternative, on the main run and on
  `fcsuti_bls_definition`, each unit's clothing rises by exactly its records for
  the UCCs the alternative names, no other component moves, and the ten UCCs add
  nothing before 2021Q2 (`apparel_rule_check`);
- the item-level path with every rule off, on the package's sample,
  reproduces the `fcsuti` run at all three stages and in every implicate, to
  within one part in a billion;
- the path's written-definition-plus-home-equity stage matches
  `fcsuti_bls_definition` unit by unit, except that each unit's utilities
  differ by its UCC 250913 records if it owns its home and its UCC 250914
  records whatever its tenure: the vacation fuels FMLI's vacation utility
  memos leave out. Each component may also differ by the unit's own residuals,
  each summary's FMLI total less its records, at most half a cent a quarter:
  `fcsuti_bls_definition` removes RNTAPY, OTHLOD, MRTPRNO, FDMAP, UTILOWN and
  UTILRNT in full, while the item rules remove only their records. Each unit's
  bound scales those residuals like its threshold, and clothing, telephone and
  home internet must match exactly. The receipt records both gaps
  (`written_stage_check`) and the thresholds' difference
  (`home_equity_stage_less_fcsuti_bls_definition_percent`).

Signed gap from BLS's corrected thresholds in percent, with home internet →
with home internet and benefits, with BLS's FCSUti index:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | −2.41 → +0.65 | −3.03 → −0.66 | −4.61 → −1.85 |
| 2020 | −2.57 → +0.39 | −2.83 → −0.58 | −5.18 → −2.14 |
| 2021 | −2.74 → +0.15 | −2.93 → −0.79 | −4.56 → −1.94 |
| 2022 | −2.68 → +0.50 | −3.23 → −0.66 | −3.67 → −1.00 |
| 2023 | −2.61 → +0.60 | −3.12 → −0.60 | −3.80 → +0.43 |
| 2024 | −1.86 → +1.44 | −3.24 → −0.52 | −3.29 → −0.73 |
| 2025 | −2.20 → +0.32 | −3.26 → −0.16 | −2.65 → −0.68 |

With the package CPI:

| Target | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | −3.02 → −0.08 | −3.65 → −1.20 | −5.04 → −2.14 |
| 2020 | −3.17 → −0.13 | −3.26 → −1.11 | −5.69 → −2.37 |
| 2021 | −2.80 → +0.02 | −3.06 → −0.85 | −4.46 → −1.95 |
| 2022 | −2.52 → +0.70 | −2.95 → −0.31 | −3.51 → −1.07 |
| 2023 | −2.77 → +0.44 | −3.28 → −0.76 | −3.74 → +0.28 |
| 2024 | −2.28 → +0.94 | −3.74 → −1.13 | −4.31 → −1.11 |
| 2025 | −3.15 → −0.44 | −3.89 → −0.97 | −3.50 → −1.58 |

The main run's choices that a switch reverses, each against the alternative, in
percent of the threshold with home internet and in-kind benefits, renter / owner
with mortgage / owner without mortgage, ranked by mean absolute effect. Turning a
rule off lets its records fall to the next rule that matches, so each row
measures what that rule alone removes, and the rows need not add to the
cumulative path. Each row re-estimates the 47th–53rd percentile band, so a shift
includes any re-ranking as well as what the row itself changes. A row whose rule
retags no record in any unit of any window (`records_tagged_unlike_main`) says
so. The current-residence row also drops the current-home shield for codes 1–4,
so it measures the property-code rules as a whole:

| Main run's choice | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---:|---:|---:|---:|---:|---:|---:|
| FMLI food at home before 2023Q2, against 80% of UCC 790210 plus UCC 190904 in every quarter | +1.84 / +1.78 / +0.39 | +1.88 / +1.82 / +0.89 | +1.69 / +2.00 / +1.89 | +1.91 / +1.75 / +2.31 | +2.61 / +1.85 / +2.79 | +2.16 / +1.16 / +3.21 | +1.37 / +0.98 / +2.50 |
| Other lodging out | −0.77 / −1.04 / −2.85 | −0.66 / −1.04 / −3.07 | −0.77 / −0.99 / −1.94 | −0.64 / −1.01 / −2.33 | −0.98 / −1.17 / −1.75 | −1.05 / −1.04 / −2.22 | −1.19 / −1.41 / −2.17 |
| Clothing from FMLI's apparel summary, against that plus every code it leaves out that the CE's Interview groupings list under “Apparel and services”, and men's suits (360110) from 2021Q2 | −0.86 / −0.94 / −1.35 | −0.63 / −0.99 / −1.93 | −0.71 / −1.10 / −0.72 | −0.63 / −0.90 / −0.90 | −0.68 / −0.84 / −0.95 | −0.55 / −0.75 / −1.64 | −0.71 / −0.60 / −0.66 |
| Rent-free units included, against excluded | −0.71 / −0.72 / −1.78 | −0.53 / −0.67 / −2.32 | −0.59 / −0.76 / −1.16 | −0.56 / −0.76 / −1.04 | −0.72 / −0.64 / −1.25 | −0.47 / −0.49 / −1.17 | −0.46 / −0.50 / −0.48 |
| Home equity out | −0.46 / −0.75 / −1.85 | −0.31 / −0.61 / −2.45 | −0.32 / −0.66 / −1.69 | −0.36 / −0.77 / −1.03 | −0.52 / −0.66 / −0.46 | −0.27 / −0.69 / −0.76 | −0.33 / −0.70 / −0.73 |
| Meals and rent as pay out | −0.71 / −0.43 / −1.39 | −0.53 / −0.37 / −2.06 | −0.57 / −0.38 / −1.12 | −0.51 / −0.39 / −1.14 | −0.45 / −0.21 / −0.90 | −0.41 / −0.09 / −0.68 | −0.32 / −0.33 / −0.44 |
| Vacation homes out | −0.34 / −0.40 / −0.78 | −0.24 / −0.33 / −1.27 | −0.43 / −0.36 / −0.55 | −0.51 / −0.38 / −1.08 | −0.33 / −0.36 / −1.68 | −0.31 / −0.38 / −1.08 | −0.28 / −0.41 / −1.30 |
| Property-code rules (current-home shield for codes 1-4; former home, other property and vacation by code for every tenure) | −0.37 / −0.45 / −0.98 | −0.29 / −0.35 / −1.76 | −0.38 / −0.30 / −1.04 | −0.33 / −0.40 / −0.76 | −0.23 / −0.38 / −0.58 | −0.33 / −0.21 / −0.64 | −0.25 / −0.25 / −0.33 |
| Former home out | −0.11 / −0.15 / −0.74 | −0.09 / −0.10 / −1.19 | −0.10 / −0.10 / −1.23 | −0.09 / −0.18 / −0.49 | −0.14 / −0.16 / −0.09 | −0.14 / −0.12 / −0.47 | −0.06 / −0.09 / −0.40 |
| Records whose property reference names no property kept, against out | +0.28 / +0.03 / +0.52 | +0.23 / +0.09 / +0.91 | +0.23 / +0.11 / +0.59 | +0.25 / +0.13 / +0.87 | +0.20 / +0.16 / +0.18 | +0.32 / +0.14 / +0.01 | +0.27 / +0.21 / +0.09 |
| Rent-free units with owners without mortgages, against renters | +0.18 / +0.00 / −0.65 | +0.19 / +0.00 / −0.76 | +0.12 / +0.00 / −0.49 | +0.13 / +0.00 / −0.38 | +0.23 / +0.00 / −0.60 | +0.21 / +0.00 / −0.52 | +0.25 / +0.00 / −0.53 |
| Other property out | −0.24 / −0.27 / −0.44 | −0.24 / −0.18 / −0.90 | −0.22 / −0.20 / −0.06 | −0.30 / −0.24 / −0.17 | −0.16 / −0.21 / −0.19 | −0.29 / −0.09 / −0.13 | −0.21 / −0.17 / +0.01 |
| Rent-free units with owners without mortgages, against the band alone | +0.00 / +0.00 / −0.65 | +0.00 / +0.00 / −0.76 | +0.00 / +0.00 / −0.49 | +0.00 / +0.00 / −0.38 | +0.00 / +0.00 / −0.60 | +0.00 / +0.00 / −0.52 | +0.00 / +0.00 / −0.53 |
| Rent-free units' records coded for a property neither owned nor rented kept as their own home's, against out | +0.06 / +0.04 / +0.08 | +0.05 / +0.06 / −0.11 | +0.02 / +0.03 / +0.04 | −0.03 / −0.04 / +0.62 | −0.06 / −0.08 / +0.73 | −0.05 / −0.06 / +0.60 | −0.01 / +0.01 / +0.47 |
| Clothing from FMLI's apparel summary, against that plus the ten other-apparel codes it leaves out from 2021Q2 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | −0.01 / −0.20 / +0.13 | −0.06 / −0.33 / +0.03 | −0.23 / −0.33 / −0.55 | −0.49 / −0.43 / −0.05 |
| Rent-free units' utility-section records coded as a rented vacation property kept as their own home's, against out | −0.00 / −0.01 / +0.06 | −0.03 / −0.04 / +0.37 | +0.02 / +0.02 / −0.26 | +0.02 / +0.03 / −0.12 | +0.05 / +0.04 / −0.18 | −0.01 / −0.02 / +0.27 | −0.00 / +0.03 / −0.09 |
| Insurance covering several properties at the most current one, against the least current | −0.01 / −0.02 / +0.20 | −0.03 / −0.00 / +0.23 | −0.03 / −0.01 / +0.24 | −0.00 / +0.01 / −0.07 | −0.00 / +0.02 / −0.14 | +0.01 / +0.01 / −0.07 | −0.00 / +0.03 / −0.01 |
| Cross-tenure items out | +0.00 / −0.10 / +0.03 | +0.02 / −0.08 / −0.15 | +0.03 / −0.07 / −0.19 | −0.02 / −0.01 / +0.03 | −0.04 / +0.00 / +0.04 | +0.00 / −0.00 / −0.11 | +0.02 / −0.06 / −0.04 |
| Food at home with UCC 190904 from 2023Q2, against 80% of UCC 790210 alone | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.07 / +0.04 / +0.20 | −0.05 / +0.05 / +0.41 |
| Renters' utilities for the current residence only, against all but rented vacation homes | −0.03 / −0.01 / +0.01 | −0.03 / −0.01 / −0.04 | −0.04 / +0.00 / −0.01 | −0.03 / −0.00 / −0.06 | +0.03 / −0.06 / −0.06 | −0.00 / −0.04 / −0.02 | −0.02 / −0.03 / −0.00 |
| Member-file adults and children, against FMLI counts | +0.03 / +0.02 / +0.04 | +0.02 / +0.04 / −0.01 | +0.02 / +0.03 / +0.04 | +0.03 / +0.04 / −0.04 | +0.04 / +0.03 / −0.02 | +0.00 / +0.03 / +0.01 | −0.00 / +0.02 / +0.02 |
| Food at home from 80% of UCC 790210 plus UCC 190904 on 2024Q2+ files, against FMLI's | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | −0.02 / +0.03 / +0.04 |
| The four shelter and utility UCCs new in the 2024Q2 housing section kept for every tenure, against the cross-tenure rule | moves no record | moves no record | moves no record | moves no record | moves no record | moves no record | moves no record |

The written-definition run's (`fcsuti_bls_definition`) clothing, narrower than
Garner and Munoz's (2021) footnote 1, against the same two alternatives, in the
same units, with each row's band re-estimated as above:

| Run's choice | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Clothing from FMLI's apparel summary, against that plus every code it leaves out that the CE's Interview groupings list under “Apparel and services”, and men's suits (360110) from 2021Q2 | −0.87 / −0.83 / −1.19 | −0.94 / −0.89 / −1.23 | −0.77 / −0.84 / −1.80 | −0.81 / −0.91 / −0.84 | −0.73 / −0.67 / −1.01 | −0.76 / −0.74 / −1.30 | −0.58 / −0.82 / −0.41 |
| Clothing from FMLI's apparel summary, against that plus the ten other-apparel codes it leaves out from 2021Q2 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | −0.04 / −0.11 / −0.13 | −0.14 / −0.15 / −0.43 | −0.22 / −0.35 / −0.52 | −0.37 / −0.49 / +0.06 |

One fixed path from the replication's own definitions to the main run, each
stage's effect on the one before, in the same units. Renters keep every
utility but rented vacation homes' through the cross-tenure stage; the
current-residence stage switches them to the current residence only, so
their owned-home and owned-vacation utilities leave there:

| Stage | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Written food, shelter and utilities definitions (pay, other lodging, vacation homes) | −1.89 / −1.56 / −2.49 | −1.74 / −1.94 / −2.21 | −1.78 / −1.68 / −3.15 | −1.70 / −1.72 / −2.72 | −1.46 / −1.68 / −3.46 | −1.43 / −1.86 / −2.68 | −1.43 / −1.77 / −4.09 |
| + home equity | −0.29 / −0.59 / −1.85 | −0.52 / −0.57 / −1.43 | −0.43 / −0.59 / −1.62 | −0.62 / −0.56 / −1.07 | −0.45 / −0.53 / −0.58 | −0.23 / −0.85 / −0.95 | −0.33 / −0.79 / −1.46 |
| + cross-tenure items (renters' utilities exempt until the next stage) | −0.11 / −0.38 / −0.19 | −0.15 / −0.38 / −0.17 | −0.22 / −0.26 / −1.23 | −0.35 / −0.10 / −0.70 | −0.22 / −0.28 / −0.34 | −0.20 / −0.16 / −0.57 | −0.06 / −0.20 / −0.67 |
| + current residence (property codes; renters' utilities for the current residence only) | −0.35 / −0.35 / −0.94 | −0.39 / −0.30 / −1.35 | −0.55 / −0.36 / −0.41 | −0.43 / −0.35 / −0.76 | −0.36 / −0.34 / −0.76 | −0.20 / −0.34 / −0.77 | −0.29 / −0.22 / −0.35 |
| + member-file sample with rent-free units | −0.69 / −0.69 / −1.83 | −0.50 / −0.64 / −2.40 | −0.57 / −0.70 / −1.26 | −0.52 / −0.73 / −1.08 | −0.68 / −0.61 / −1.18 | −0.48 / −0.46 / −1.14 | −0.49 / −0.51 / −0.41 |
| + food at home from 80% of UCC 790210 plus UCC 190904 on 2024Q2+ files | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | +0.00 / +0.00 / +0.00 | −0.02 / +0.03 / +0.04 |

Standard errors of `fcsuti_bls_definition`'s thresholds (with its three
departures from Garner and Munoz's (2021) footnote 1 noted above) in
dollars, with home internet / with home internet and benefits / BLS's published
standard error:

| Year | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | 162 / 190 / 204 | 213 / 207 / 201 | 333 / 451 / 328 |
| 2020 | 197 / 224 / 257 | 217 / 202 / 224 | 400 / 509 / 334 |
| 2021 | 222 / 242 / 242 | 216 / 226 / 286 | 314 / 491 / 259 |
| 2022 | 284 / 298 / 308 | 288 / 260 / 319 | 553 / 569 / 439 |
| 2023 | 280 / 266 / 345 | 240 / 275 / 330 | 633 / 687 / 517 |
| 2024 | 279 / 239 / 325 | 298 / 340 / 303 | 659 / 636 / 682 |
| 2025 | 279 / 348 / 393 | 371 / 370 / 327 | 795 / 723 / 560 |

The same run's gap to BLS in percent with home internet and benefits, with its
standard error in parentheses, which treats BLS's threshold as fixed:

| Year | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | +1.82 (0.66) | +0.77 (0.71) | +1.12 (1.84) |
| 2020 | +1.46 (0.75) | +0.75 (0.68) | +1.81 (2.02) |
| 2021 | +1.50 (0.78) | +0.54 (0.73) | +0.96 (1.89) |
| 2022 | +1.83 (0.87) | +0.53 (0.77) | +1.55 (2.00) |
| 2023 | +1.88 (0.71) | +0.64 (0.74) | +2.76 (2.25) |
| 2024 | +2.34 (0.61) | +0.45 (0.87) | +1.78 (1.94) |
| 2025 | +1.18 (0.84) | +0.74 (0.90) | +0.71 (2.11) |

2022–2025 growth of `package_bls_definition` and `fcsuti_bls_definition` (with
their three departures from Garner and Munoz's (2021) footnote 1 noted above),
with standard errors in parentheses:

| Tenure | With home internet | With home internet and benefits | Stage's change, points | Degrees of freedom | Imputed terms removed |
|---|---:|---:|---:|---:|---:|
| Package composite CPI |  |  |  |  |  |
| Renter | +20.50% (1.03) | +20.10% (1.01) | −0.40 (0.83) | 24 | +20.43% (1.38) |
| Owner with mortgage | +20.31% (0.90) | +20.66% (0.91) | +0.34 (0.64) | 37 | +20.54% (0.95) |
| Owner without mortgage | +22.99% (3.35) | +18.48% (2.89) | −4.52 (3.06) | 36 | +18.29% (2.98) |
| BLS's FCSUti index |  |  |  |  |  |
| Renter | +21.64% (0.99) | +21.37% (1.00) | −0.26 (0.85) | 17 | +21.92% (1.38) |
| Owner with mortgage | +21.58% (0.85) | +21.87% (0.95) | +0.29 (0.61) | 39 | +21.79% (0.99) |
| Owner without mortgage | +23.59% (3.29) | +19.64% (3.06) | −3.96 (3.14) | 38 | +19.49% (3.15) |

Standard errors of the main run's thresholds in dollars, with home internet /
with home internet and benefits / BLS's published standard error:

| Year | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | 192 / 208 / 204 | 170 / 203 / 201 | 333 / 422 / 328 |
| 2020 | 172 / 194 / 257 | 189 / 220 / 224 | 383 / 581 / 334 |
| 2021 | 147 / 196 / 242 | 246 / 233 / 286 | 333 / 497 / 259 |
| 2022 | 275 / 265 / 308 | 251 / 296 / 319 | 376 / 596 / 439 |
| 2023 | 278 / 302 / 345 | 289 / 283 / 330 | 656 / 638 / 517 |
| 2024 | 301 / 262 / 325 | 239 / 278 / 303 | 557 / 656 / 682 |
| 2025 | 304 / 324 / 393 | 370 / 369 / 327 | 669 / 607 / 560 |

The main run's gap to BLS in percent with home internet and benefits, with
its standard error in parentheses, which treats BLS's threshold as fixed:

| Year | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | +0.65 (0.72) | −0.66 (0.70) | −1.85 (1.72) |
| 2020 | +0.39 (0.65) | −0.58 (0.74) | −2.14 (2.30) |
| 2021 | +0.15 (0.63) | −0.79 (0.75) | −1.94 (1.91) |
| 2022 | +0.50 (0.78) | −0.66 (0.87) | −1.00 (2.10) |
| 2023 | +0.60 (0.81) | −0.60 (0.77) | +0.43 (2.09) |
| 2024 | +1.44 (0.67) | −0.52 (0.71) | −0.73 (1.99) |
| 2025 | +0.32 (0.78) | −0.16 (0.89) | −0.68 (1.77) |

2022–2025 growth of both item-level runs, with standard errors in
parentheses:

| Tenure | With home internet | With home internet and benefits | Stage's change, points | Degrees of freedom | Imputed terms removed |
|---|---:|---:|---:|---:|---:|
| Package composite CPI |  |  |  |  |  |
| Renter | +21.35% (0.95) | +20.76% (0.96) | −0.59 (0.80) | 16 | +21.25% (1.41) |
| Owner with mortgage | +20.43% (0.83) | +20.81% (0.98) | +0.38 (0.65) | 20 | +20.71% (1.02) |
| Owner without mortgage | +20.65% (3.00) | +20.01% (2.96) | −0.63 (3.13) | 33 | +19.89% (2.99) |
| BLS's FCSUti index |  |  |  |  |  |
| Renter | +22.76% (0.96) | +21.93% (0.99) | −0.83 (0.90) | 19 | +22.40% (1.47) |
| Owner with mortgage | +21.58% (0.88) | +22.22% (1.00) | +0.65 (0.75) | 25 | +22.13% (1.07) |
| Owner without mortgage | +21.91% (2.71) | +21.03% (3.13) | −0.88 (3.12) | 27 | +20.90% (3.14) |

Each unit's kept and removed amounts and its member roles stay fixed across
replicates.

### Imputed amounts and threshold growth

In-band amounts, 2022 to 2025:

| Series | All imputed benefits | Rental assistance per renter | School lunch |
|---|---:|---:|---:|
| BLS | \$855 → \$1,257 (+\$401) | \$738 → \$1,243 (+\$505) | \$500 → \$742 (+\$242) |
| Ours, package CPI | \$1,029 → \$1,170 (+\$141) | \$1,347 → \$1,448 (+\$101) | \$413 → \$563 (+\$150) |
| Ours, FCSUti index | \$1,022 → \$1,178 (+\$156) | \$1,345 → \$1,484 (+\$139) | \$411 → \$566 (+\$154) |

BLS's imputed benefits rise \$401, and we estimate that ours rise \$141 with
the package CPI and that all five of our implicates' rises, \$23–\$308, fall
short of BLS's with either deflator. We estimate that rental assistance across
all units in the band supplies \$174 of the difference and school lunch \$92.

From the 2019 to the 2022 thresholds, BLS's rental assistance per renter rises
17%, and we estimate that ours rises 14% and, for the 2019–2023 thresholds,
exceeds BLS's by 58–87% (\$1,347 against \$738 in 2022). From 2022 to 2025,
BLS's amount rises \$505, and we estimate that ours rises \$101, with a standard
error of \$452 ([rises in imputed amounts](#rises-in-imputed-amounts)). That
standard error covers our rise alone: BLS's rise carries sampling error of its
own from many of the same CE interviews, and BLS publishes no replicate
estimates that would show how the two move together. We have not established
what produces the level gap or what raised BLS's amount in 2024 and 2025.

The imputed terms in each threshold, 2022 to 2025. Each cell lists renters /
owners with mortgages / owners without mortgages. The share of growth beyond
CPI-U equals `(I_2025 − π × I_2022) / (T_2025 − π × T_2022)`, where `I` sums the
imputed terms in threshold `T` under each accounting and `π` = 1.1001, CPI-U's
ratio. In the last two columns, we hold each band fixed and compare threshold
growth with and without those terms.

| Series | Share of growth beyond CPI-U, Other spread, % | Share of growth beyond CPI-U, Other separate, % | Points of growth, Other spread | Growth without imputed terms, Other spread, % |
|---|---:|---:|---:|---:|
| BLS | 12.9 / 4.9 / 7.6 | 11.8 / 3.5 / 5.8 | +1.18 / +0.38 / +0.60 | 20.97 / 21.23 / 20.03 |
| Ours, package CPI | 1.5 / 2.3 / 2.5 | 1.5 / 2.0 / 2.3 | −0.32 / +0.09 / +0.09 | 19.88 / 20.88 / 21.42 |
| Ours, FCSUti index | 2.4 / 2.2 / 2.5 | 2.3 / 1.9 / 2.2 | −0.26 / +0.09 / +0.09 | 20.94 / 22.13 / 21.74 |

Threshold growth with home internet and benefits less BLS's, in percentage
points, with imputed terms kept → removed from both series
(`package_bls_definition` and `fcsuti_bls_definition` depart from Garner and
Munoz's (2021) footnote 1 on clothing, restaurant alcohol from 2023Q2 and
non-primary-residence items in FMLI summaries):

| Tenure | `package` (broad) | `fcsuti` (broad) | `package_bls_definition` (three footnote-1 departures) | `fcsuti_bls_definition` (three footnote-1 departures) |
|---|---:|---:|---:|---:|
| Renter | −2.58 → −1.09 | −1.46 → −0.02 | −2.04 → −0.54 | −0.77 → +0.95 |
| Owner with mortgage | −0.65 → −0.36 | +0.61 → +0.90 | −0.96 → −0.70 | +0.26 → +0.56 |
| Owner without mortgage | +0.87 → +1.38 | +1.20 → +1.71 | −2.16 → −1.74 | −1.00 → −0.54 |

We estimate that removing imputed terms from both series narrows the renter
shortfall from −2.58 to −1.09 points with the package CPI, closes it with BLS's
index (−1.46 to −0.02) and moves owners' figures by 0.28–0.51 points. We
estimate that the four renter figures with imputed terms removed carry
between-implicate standard deviations of 0.58–0.65 points. BLS's thresholds
draw on many of the same CE interviews as ours, so the [standard errors of
growth](#growth-from-2022-to-2025) do not measure how much of these gaps
sampling could explain.

Holding each band fixed leaves out rank shifts. Imputed benefits also reorder
units, and we estimate that the reordering moves the replication's 2022–2025
growth by a further +0.05 points for renters, −0.28 for owners with mortgages
and −1.70 for owners without mortgages. BLS publishes no unit-level values, so
we can't measure its rank shifts.

2022–2025 growth with home internet and benefits, under each definition and
deflator (`package_bls_definition` and `fcsuti_bls_definition` carry the three
footnote-1 departures noted above):

| Tenure | BLS corrected | `package` (broad) | `fcsuti` (broad) | `package_bls_definition` (three footnote-1 departures) | `fcsuti_bls_definition` (three footnote-1 departures) |
|---|---:|---:|---:|---:|---:|
| Renter | +22.15% | +19.56% | +20.69% | +20.10% | +21.37% |
| Owner with mortgage | +21.61% | +20.96% | +22.22% | +20.66% | +21.87% |
| Owner without mortgage | +20.63% | +21.50% | +21.84% | +18.48% | +19.64% |

## Sampling uncertainty

The CE Interview Survey's public-use files carry 44 replicate weights,
`WTREP01`–`WTREP44`, beside the full-sample weight `FINLWT21`. BLS builds them
by balanced repeated replication: it divides the sampled primary sampling units
into 43 strata and splits each stratum's consumer units at random into two half
samples. Each replicate keeps one half sample per stratum, and BLS picks the
44 combinations with a 44 × 44 Hadamard matrix
([Handbook of Methods](https://www.bls.gov/opub/hom/cex/calculation.htm)). We
rerun each estimate `θ` under each replicate weight `r` and estimate its
variance as

```text
V = Σ_r (θ_r − θ)² / (44 × (1 − k)²)
```

BLS used the standard form, `k = 0`, through 2024 CE data and switched to
Fay's method, `k = 0.5`, with 2025 data
([CE standard errors](https://www.bls.gov/cex/ce-standarderrors.htm)). Our
windows use interviews from 2014Q2 through 2025Q1, all from the 2014–2024
releases, so we set `k = 0`. In each of those quarters, every record carries 22
positive replicate weights and 22 blank ones, and
`scripts/estimate_ce_replicate_uncertainty.py` stops if any record carries a
different number of positive weights.

We rerun the whole replication, home internet included, under each replicate's
weights. Consumer units with a zero weight drop out, and we recompute the
package CPI's component weights (internet's among them), the 47th–53rd
percentile band and the band means with the replicate's weights. The run with
home internet adds no benefits; for the run with home internet and benefits, we
add each implicate's imputed amounts to the same units before we select the
band. Each record keeps its replicate weights in every window that holds it, so
the standard errors of growth account for the quarters two windows share, eight
between the 2022 and 2025 windows.

We keep each implicate's imputed amounts from the full-sample run in every
replicate. We fit the CPS ASEC participation and amount models and the CE rent
model once, with full-sample weights. For each implicate, we draw the models'
parameters from normal distributions centered on their estimates, so the spread
across implicates carries part of the models' estimation uncertainty. We scale
each model's weights to mean one and take the inverse of its ridge-penalized
information as the draws' covariance. The penalty narrows those draws, and we
estimate the covariances as if units were independent, so they leave out the
CPS ASEC's and the CE's strata and clusters. The replicates leave out the
sampling error of the CPS ASEC donor pools behind the school lunch hot deck and
predictive mean matching. The CE income behind each unit's poverty ratio,
`FINCBTXM`, averages BLS's five income imputations, so our standard errors
leave out their spread as well. In the FCSUti run, we take every price factor
from
BLS's published index, so the factors stay the same in every replicate.

From one quarter to the next, every consumer unit interviewed in both keeps its
pattern of positive and blank replicate weights, except across two pairs of
quarters. Of the units interviewed in both 2015Q1 and 2015Q2, 1.9% of 2,644 keep
it, and of those interviewed in both 2016Q4 and 2017Q1, 3.4% of 3,979 do. For
a unit whose pattern changed, its interviews before and after the change can
fall in different half samples under one replicate number, so the replicates can
miss part of the correlation between those interviews. The 2019 window spans
both changes, the 2020 and 2021 windows span the 2016Q4–2017Q1 change, and the
2022–2025 windows span neither.

For the run with home internet and benefits, we combine the five implicates by
Rubin's rules (Rubin 1987): the total variance adds the implicates' mean
replicate variance to 1.2 times the variance of their full-sample estimates.
Degrees of freedom follow Barnard and Rubin (1999), with the 43 strata as
complete-data degrees of freedom, and figures for the run with home internet
keep 43. Each estimate below comes from the mean threshold across implicates.
Each growth figure comes from those means too, while the standard error beside
it belongs to Rubin's mean of the implicates' growth; in every run, the two
differ by at most 0.01 points.

`scripts/estimate_ce_replicate_uncertainty.py` reruns all 44 replicates for
2019–2025 under both deflators and writes
`spm_calculator/data/current/ce_replicate_uncertainty_2019_2025.json`, which
stores every replicate's estimate. The script stops unless the full-sample run
reproduces the thresholds and band amounts above.

### Levels

Standard errors of each threshold in dollars with the package CPI, with home
internet / with home internet and benefits / BLS's published standard error:

| Year | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019 | 213 / 240 / 204 | 192 / 202 / 201 | 300 / 392 / 328 |
| 2020 | 226 / 226 / 257 | 252 / 249 / 224 | 312 / 411 / 334 |
| 2021 | 234 / 228 / 242 | 270 / 266 / 286 | 379 / 489 / 259 |
| 2022 | 264 / 280 / 308 | 282 / 307 / 319 | 585 / 640 / 439 |
| 2023 | 214 / 231 / 345 | 343 / 328 / 330 | 732 / 716 / 517 |
| 2024 | 221 / 244 / 325 | 347 / 348 / 303 | 820 / 695 / 682 |
| 2025 | 379 / 299 / 393 | 414 / 418 / 327 | 519 / 796 / 560 |

With home internet and benefits, we estimate that our standard errors run
0.67–1.18 times BLS's published ones for renters, 0.93–1.28 times for owners
with mortgages and 1.02–1.88 times for owners without mortgages. Deflating with
BLS's index instead moves each end of those ranges by 0.06 or less. Our
standard errors equal 0.60–0.99% of the threshold for renters and owners with
mortgages and 1.53–2.19% for owners without mortgages, who hold less than a
tenth of our band by weight. Sampling supplies at least 80% of each level's
variance, and the degrees of freedom range from 25 to 40. Garner (2010)
computed the standard errors of BLS's 2006–2008 experimental thresholds by
balanced repeated replication with the CE's 44 replicate weights, as we do
([BLS Working Paper
436](https://www.bls.gov/osmr/research-papers/2010/pdf/ec100040.pdf)). Garner
and Gudrais (2018) base theirs on the same 44 replicates. BLS's methods page
and workbooks do not say how its current replicates treat the percentile band
or the imputed benefits. Its thresholds draw on many of the same CE interviews
as ours, so these standard errors do not measure how much sampling could
explain of any gap between our thresholds and BLS's.

### Growth from 2022 to 2025

2022–2025 growth, with standard errors in parentheses. The degrees of freedom
apply to the stage's change, and in the last column we remove the imputed terms
from both thresholds, as in the
[comparison with BLS components](#imputed-amounts-and-threshold-growth):

| Tenure | With home internet | With home internet and benefits | Stage's change, points | Degrees of freedom | Imputed terms removed |
|---|---:|---:|---:|---:|---:|
| Package composite CPI |  |  |  |  |  |
| Renter | +19.82% (1.03) | +19.56% (1.01) | −0.26 (0.82) | 20 | +19.88% (1.31) |
| Owner with mortgage | +21.15% (0.90) | +20.96% (1.04) | −0.19 (0.67) | 23 | +20.88% (1.07) |
| Owner without mortgage | +23.12% (2.92) | +21.50% (3.15) | −1.62 (3.18) | 29 | +21.42% (3.19) |
| BLS's FCSUti index |  |  |  |  |  |
| Renter | +21.11% (0.99) | +20.69% (0.99) | −0.43 (0.81) | 20 | +20.94% (1.33) |
| Owner with mortgage | +22.13% (0.90) | +22.22% (1.02) | +0.09 (0.69) | 18 | +22.13% (1.05) |
| Owner without mortgage | +22.99% (2.71) | +21.84% (2.86) | −1.16 (3.01) | 35 | +21.74% (2.93) |

We estimate that the stage's change in 2022–2025 growth lies within one
standard error of zero in every tenure with either deflator. Renters' −0.43
points with BLS's index comes closest to that bound, at 0.52 standard errors.
With the package CPI, 95% intervals for the change run from −1.97 to +1.45
points for renters, −1.57 to +1.18 for owners with mortgages and −8.13 to +4.89
for owners without. With either deflator, the implicates' spread supplies 8–30%
of each change's variance, and the degrees of freedom fall to 18–35. Across
both deflators, we estimate that growth with home internet, with and without
benefits, carries standard errors of 0.90–1.04 points for renters and owners
with mortgages and 2.71–3.15 for owners without mortgages.

### Yearly growth

The stage's change in each year's growth with the package CPI, in percentage
points, with standard errors:

| Years | Renter | Owner with mortgage | Owner without mortgage |
|---|---:|---:|---:|
| 2019–2020 | +0.11 (0.38) | +0.20 (0.29) | −0.76 (1.14) |
| 2020–2021 | −0.24 (0.40) | −0.29 (0.34) | +1.37 (1.31) |
| 2021–2022 | +0.26 (0.43) | +0.10 (0.40) | +0.52 (1.85) |
| 2022–2023 | −0.43 (0.62) | +0.15 (0.46) | +0.01 (1.82) |
| 2023–2024 | −0.06 (0.48) | +0.24 (0.44) | −3.17 (2.03) |
| 2024–2025 | +0.24 (0.66) | −0.55 (0.50) | +1.71 (2.87) |

We estimate that no yearly change reaches two standard errors with either
deflator: the largest, owners without mortgages' change from 2023 to 2024,
reaches 1.56 with the package CPI and 1.52 with BLS's index. With the package
CPI, we estimate that each year's growth with home internet, with and without
benefits, carries standard errors of 0.38–0.69 points for renters and owners
with mortgages and 1.09–2.18 for owners without mortgages. For example, renter
growth from 2024 to 2025 runs 4.82% with home internet and benefits and 4.58%
with home internet, with standard errors of 0.55 and 0.67 points.

### Rises in imputed amounts

The 2022–2025 rise in mean in-band amounts, BLS's beside ours with standard
errors:

| Amount | BLS | Package composite CPI | BLS's FCSUti index |
|---|---:|---:|---:|
| All imputed benefits | +\$401 | +\$141 (189) | +\$156 (186) |
| Rental assistance per renter | +\$505 | +\$101 (452) | +\$139 (434) |
| School lunch | +\$242 | +\$150 (46) | +\$154 (45) |

With the package CPI, we estimate that our in-band amounts carry standard
errors of \$74–\$121 in each threshold year for all imputed benefits,
\$157–\$321 for rental assistance per renter and \$16–\$35 for school lunch.
Within each implicate and under either deflator, we estimate that the two
windows' replicate deviations from the full sample correlate at −0.20 to +0.39,
and the implicates' full-sample amounts covary negatively across the windows,
so each rise's standard error exceeds both years'. With either deflator, the
implicates' spread supplies 45–55% of each rise's variance.

## Limitations

- Every run but the two clothing alternatives takes clothing from FMLI's apparel
  summary, which is narrower than Garner and Munoz (2021, footnote 1) in every
  quarter, and every run keeps restaurant alcohol from 2023Q2, which that footnote
  leaves out. Every run except `food_no_190904` holds UCC 190904 in food at
  home, which BLS's SPM methods page doesn't name (the CE dictionary and 2023
  erratum include it in `FDHOME` for 2023Q2–2024Q1 and `GROCER` from 2024Q1):
  `fcsuti_item_level` and `package_item_level` carry it in full from 2023Q2
  (`food_no_190904` drops it from 2023Q2), and the four summary runs hold it in
  FMLI's summary through 2024Q1 and at 80 percent, inside `GROCER`, from
  2024Q2. The item-level runs depart from published text in three more places: they
  count renters' utilities for the current residence only, where the footnote
  counts them for any property but a rented vacation home; they keep rent-free
  units, where Schild (2023) leaves them out; and they count rent-free units'
  utility-section records coded as a rented vacation property as their own home's,
  against that code's label. They also read our mapping of CE expenditure-file
  property codes to the current residence ([detailed
  records](#food-shelter-and-utilities-from-detailed-records)), and the
  rental-assistance imputation's paid rent still includes rent for rented units
  other than the one the CE interviewed (`SAMP_UN` 2), which those runs remove
  from shelter.
- BLS has not published its imputation code. Our models follow its
  methods page, and their covariates differ from the set Garner and Gudrais
  (2018) list for BLS's earlier models.
- The rental model is a log-normal Tobit on CE unit characteristics and
  takes reported rents as exact. We fit it to each reference year separately
  and draw each market rent; Garner and Gudrais (2018) pool the window's
  years and assign each assisted unit its predicted rent. The public files
  do not identify rent-controlled units, and the market-rent fit keeps
  renters who receive reduced rent as pay.
- School lunch donor values for reference years 2014–2017 come from the
  USDA formula; later years use Census `SPM_SCHLUNCH` values.
- BLS says it assigns school lunch by the traditional method before and
  after the COVID-19 period. The stage uses Census's `SPM_SCHLUNCH` values
  for every reference year from 2018, and from reference year 2023 Census
  estimates those values with its fall 2022 method (Census SPM technical
  documentation).
- The imputation assigns school lunch only to households it imputes as
  receiving free, reduced-price or universal-free lunch. Census also
  values paid lunches and, in some years, P-EBT or summer EBT for
  households without free or reduced-price lunch.
- Census accounts for P-EBT in its school lunch values for reference years 2020
  and 2021. For 2022, it counts summer P-EBT (summer EBT in its technical
  documentation) and excludes school-year P-EBT. States paid both forms on EBT
  cards ([Census SPM technical
  documentation](https://www2.census.gov/programs-surveys/supplemental-poverty-measure/datasets/spm/spm_techdoc.pdf),
  last updated September 15, 2026; [Shrider
  2023](https://www.census.gov/content/dam/Census/library/working-papers/2023/demo/SEHSD-WP-2023-20.pdf)).
  BLS says it follows Census's COVID-era methods, so the stage does too, but by
  BLS's reasoning for leaving out SNAP, reported food spending may already
  include those benefits.
- WIC applies the Census SPM team's state averages to every reference year
  we assign WIC; Census has used state averages since its revised 2019
  estimates. Where the CE withholds the state, the unit takes the weighted
  mean value of known-state units in its region and collection quarter whose
  state had not finished WIC EBT. Where it also withholds the region, the
  unit counts as having finished WIC EBT and gets no WIC.
- All participation models share one covariate set across programs and
  years, and the CE and CPS income concepts differ.
- We take home internet from UCC 690114 alone and price it with CUUR0000SEEE03,
  whose published 2025 average covers the 11 months other than October. BLS has
  not published the UCCs or the price series behind its home internet term.
- The package's archived replication excludes home internet, and the
  canonical forecast, nowcast and projections exclude it until we next
  rebuild the forecast.
- BLS applies an annual-average FCSUti CPI-U to quarterly CE data and does not
  say which year's average each quarter gets. We use the average for each
  interview's collection year.
- From reference year 2020, the year of the statutory deadline, we add no
  WIC in any state, even where the middle of a unit's reference period falls
  before the deadline. Six states finished during 2020 before the deadline,
  and FNS dates six others and DC after it. With each state's own date, we
  estimate that the 2021–2025 thresholds move by −\$9 to +\$19.
- BLS's written shelter, utilities and food definitions come from Garner and
  Munoz (2021) and slide 40 of Garner (2020). The runs that apply them depart
  from the former's footnote 1 in their clothing, their restaurant alcohol from
  2023Q2 and the property they count ([written
  definitions](#blss-written-shelter-utilities-and-food-definitions) lists each).
  BLS's thresholds also carry later refinements and corrections,
  so its method may differ.
- We hold each band fixed when we compare growth with BLS, and BLS publishes
  no unit-level values that would show its rank shifts.
- We hold each implicate's imputed amounts fixed across the CE replicates and
  never refit the imputation models, whose parameter draws come from
  ridge-penalized covariances that treat units as independent. The standard
  errors leave out the sampling error of the CPS ASEC donor pools. The CE
  income behind each unit's poverty ratio averages BLS's five income
  imputations, so their spread stays out as well.
- Most consumer units interviewed across 2015Q1 and 2015Q2, or across 2016Q4
  and 2017Q1, changed replicate patterns, so the replicates for the 2019–2021
  windows can miss part of the correlation between a unit's interviews.

## Run it

The imputation runs as an optional stage that composes the public functions
of `spm_calculator.ce_threshold` and leaves the default replication, its
September 8 receipt and the code identities that seal the [canonical
forecasts](rolling-forecasts.md) unchanged. Before the stage runs,
`spm_calculator.ce_internet.add_home_internet` adds home internet to the run.

The imputation needs SciPy, which the `inkind` extra installs:
`uv pip install "spm-calculator[inkind]"`, or `uv sync --extra inkind`
in a checkout. `ce_units` comes from `ce_inkind.ce_unit_covariates` and
`cps_donors` from `cps_asec.load_household_donors`.

```python
from spm_calculator.ce_inkind import InKindConfig, impute_in_kind
from spm_calculator.ce_inkind_stage import (
    prepare_out_of_pocket,
    replicate_with_in_kind,
)
from spm_calculator.ce_internet import (
    INTERNET_COLUMN,
    add_home_internet,
    read_internet_costs,
    with_internet_cpi,
)

# Each FMLI quarter gets its units' UCC 690114 costs before the window
# is assembled: frame[INTERNET_COLUMN] = read_internet_costs(frame).
cpi = with_internet_cpi(cpi)
run = prepare_out_of_pocket(
    ce_window, 2025, youth_policy="exclude_unresolved", cpi_series=cpi
)
run = add_home_internet(run, cpi)
imputation = impute_in_kind(ce_units, cps_donors, InKindConfig(implicates=5))
result = replicate_with_in_kind(run, imputation.for_target(0, 2025))
result["thresholds"], result["out_of_pocket"]["thresholds"]
result["without_home_internet"]["thresholds"]
```

`result["out_of_pocket"]` holds the thresholds with home internet and no
benefits, and `result["without_home_internet"]` the package's thresholds
without home internet or benefits.

`scripts/replicate_ce_inkind.py` builds `ce_units` and `cps_donors` from cached
CE Interview bundles (2014–2024) and CPS ASEC public-use files (2015–2025),
runs 2019–2025 without home internet or benefits, with home internet, and with
home internet and benefits, repeats all three with BLS's FCSUti index as the
deflator, and writes
`spm_calculator/data/current/ce_inkind_replication_2019_2025.json`. It reads
home internet from the MTBI files in the same bundles and makes no network
requests. It stops with an error unless the run without home internet or
benefits matches the September 8 replication's archived receipt exactly and an
all-zero in-kind table reproduces the run with home internet exactly.

### Receipt keys

In the replication and components receipts, each target year holds one
record per run. The replication receipt also records each run's gap to BLS's
corrected thresholds in each year's `results` entry, and its growth in each
year pair's `decompositions` entry (such as `2022-2025`) and that entry's
`fcsuti_deflated`:

| Run | Year record | Gap | Growth |
|---|---|---|---|
| Without home internet or benefits | `without_home_internet` | `gap_percent_without_home_internet` | `growth_percent_without_home_internet` |
| With home internet | `without_in_kind` | `gap_percent_without` | `growth_percent_without` |
| With home internet and benefits | `with_in_kind` | `gap_percent_with` | `growth_percent_with` |

Each year's `fcsuti_deflated` entry holds the three year records,
`gap_percent_without`, `gap_percent_with` and `home_internet_percent` for the
runs with BLS's FCSUti index as the deflator.

The replication receipt's `stage_effects` holds each step's effect:
`home_internet_dollars` and `home_internet_percent` from the first run to the
second, and `in_kind_dollars` and `in_kind_percent` from the second to the
third. The components receipt's `home_internet` record sets our home internet
term beside BLS's under each accounting, in the band with home internet and
benefits. The replicate receipt reports `without_in_kind` and `with_in_kind`
only, both with home internet.

Keys that compare the run with benefits to the run before it measure benefits
against the run with home internet. In the replication receipt, these are
`in_kind_lift_percent` (equal to `stage_effects.in_kind_percent`), the
`in_kind_lift_percent` of each year's `fcsuti_deflated` entry,
`component_lift_percent`, `share_of_gap_closed` and
`in_kind_percentage_points_by_implicate`, plus the `in_kind` entries of
`package_cpi`, `bls_fcsuti_index` and `fcsuti_deflated.decomposition` in each
`decompositions` pair. In the components receipt's `growth_2022_2025`, they are
`growth_without_stage`, `growth_with_stage`, `stage_change_points`,
`stage_change_by_implicate`, `stage_change_between_implicate_sd` and
`other_spread.rank_shift_points`. In the replicate receipt, they are
`in_kind_lift_percent` and `stage_change_points`, and its
`checks.full_sample.with_home_internet_matches_replication_receipt` checks the
run with home internet against the replication receipt.

In the replication receipt, home internet also enters each `decompositions`
pair's `counterfactual_base_window_in_target_prices`, the `total`,
`out_of_pocket_total` and `real_out_of_pocket` entries of its decompositions,
and every threshold and growth figure in `wic_ebt_by_state_sensitivity`. It
enters `package_cpi`'s `price` entries too, because the package CPI weights
home internet.

Replication receipts at schema version 1, components receipts at schema
versions 1 and 2, and replicate receipts at schema version 1 whose `inputs`
have no `internet_cpi` hold no run with home internet. In them, the keys for
the run with home internet (`without_in_kind`, `gap_percent_without`,
`growth_percent_without`, `band.without` and `methodology_id_without`) hold the
run without home internet or benefits, the keys for the run with home internet
and benefits hold the run with benefits and without home internet, and the same
keys compare those two runs. In those components receipts, our
`band.pooled.internet` holds zero, so under Other spread `terms.internet`
equals minus BLS's whole home internet term. Under Other separate at schema
version 2, our home internet term keeps the tenure's broadband difference from
the band mean, which moves `terms.internet` by up to 0.012 points in 2023–2025.
At schema version 1, `rank_shift_points` sits directly under each tenure.
Replicate receipts at schema versions 1 and 2 name the full-sample check
against the replication receipt
`checks.full_sample.out_of_pocket_matches_replication_receipt`.

The components receipt's `fcsuti_item_level` and `package_item_level` runs
hold full year records, with `band_item_pieces` beside `band_pieces`. Its
`item_level` entry holds each window's item-level checks
(`definition_check`, whose `mtbi_items` counts linked records by section and
`member_roles` counts members and code-3 units), each leave-one-out variant's thresholds at the three
stages and the main run's effect over it (`leave_one_out`, ranked in
`leave_one_out_ranking`; `records_tagged_unlike_main` counts the records
`no_property_code_cross_tenure` retags), the clothing alternatives on
`fcsuti_bls_definition` (`definition_run_apparel`) and their unit-level gate
(`apparel_rule_check`), the cumulative path (`cumulative`, whose `order`
lists the stages in path order, since the receipt's keys are sorted), the
path with every rule off against the `fcsuti` run (`all_rules_off_check`),
and the written-definition-plus-home-equity stage against
`fcsuti_bls_definition`, unit by unit (`written_stage_check`) and in the
thresholds (`home_equity_stage_less_fcsuti_bls_definition_percent`). The
uncertainty receipt's `checks.item_level_runs` records an every-rule-off
check of its own on each full sample: replicate 0's out-of-pocket thresholds
with home internet against the `fcsuti` run's.

## Forecast windows: a proposed design

The stage covers observed windows only. The
[rolling forecasts](rolling-forecasts.md) project a future window by
copying same-season donor quarters, keeping each donor's `NEWID`, and
scaling monetary columns, then anchor national levels as
`published_2025 × replication_T / replication_2025`. A follow-up could
carry the stage into those windows:

1. Impute the window's observed quarters with the latest CPS ASEC
   donors. Projected copies keep their donor's `NEWID`, which the
   imputation requires to be unique, and the stage gives every row that
   shares a `NEWID` that unit's amounts.
2. Revalue projected quarters with each target year's program rules:
   school lunch with the reimbursement rates USDA publishes each July
   (adjusted with the CPI-U Food Away From Home series, per the Federal
   Register notices); WIC stays zero; broadband becomes zero from
   reference year 2025, since the ACP ended in June 2024 (Census SPM
   technical documentation); LIHEAP and rental assistance scale with the
   window's price factor.
3. Anchor with the stage on, `published_2025 × R_in_kind(T) /
   R_in_kind(2025)`, and keep any direct forecast of the in-kind ratio as
   a cross-check only.

Nothing in the canonical forecast uses the stage. The canonical forecast,
nowcast and projections also exclude home internet until we next rebuild the
forecast; a rebuild that adds it would read UCC 690114 for each donor quarter
and price it with CUUR0000SEEE03.

## Files

- `spm_calculator/ce_inkind.py`: the imputation.
- `spm_calculator/ce_inkind_stage.py`: the stage that adds a table of
  amounts to the CE frame and re-estimates thresholds.
- `spm_calculator/ce_internet.py`: home internet from MTBI UCC 690114 and
  its place in the FCSUti composite CPI.
- `scripts/fetch_internet_cpi.py` and
  `spm_calculator/data/bls/cpi_internet_receipt.json`: the CPI-U internet
  series and BLS's API responses.
- `spm_calculator/ce_decomposition.py`: the growth decomposition and
  BLS's published FCSUti levels, 2002–2025.
- `spm_calculator/cps_asec.py`: CPS ASEC household donors.
- `spm_calculator/data/inkind/`: USDA lunch rates and donated-food values,
  USDA's national WIC food costs and WIC EBT dates, official poverty
  thresholds, and the Census lunch values the differential test checks, each
  with its source, and the Census SPM team's state WIC food costs as
  received.
- `scripts/build_inkind_parameters.py`: rebuilds the poverty-threshold
  and observed-lunch files.
- `scripts/replicate_ce_inkind.py` and
  `spm_calculator/data/current/ce_inkind_replication_2019_2025.json`: the
  2019–2025 run and its receipt, with code, data and parameter hashes.
- `spm_calculator/ce_bls_shares.py`: in-band components for BLS and the
  replication, and BLS's written shelter, utilities and food definitions.
- `spm_calculator/ce_detailed_items.py`: the item-level food, shelter and
  utilities rules, read from MTBI records and EXPN property codes.
- `spm_calculator/ce_item_sample.py`: the item-level runs' sample, from member
  roles, with rent-free units.
- `spm_calculator/data/current/bls_spm_shares.xlsx`: BLS's threshold shares
  ([source](https://www.bls.gov/pir/spm/spm_shares.xlsx)).
- `scripts/compare_ce_inkind_bls_shares.py` and
  `spm_calculator/data/current/ce_inkind_bls_components_2019_2025.json`:
  the comparison and its receipt. `scripts/render_ce_inkind_bls_tables.py`
  prints this page's comparison tables from the receipt.
- `spm_calculator/ce_replicates.py`: replicate weights, replicate variances,
  Rubin's rules and the replicate runs.
- `scripts/estimate_ce_replicate_uncertainty.py` and
  `spm_calculator/data/current/ce_replicate_uncertainty_2019_2025.json`: the
  replicate runs and their receipt, which stores every replicate's estimate.
  `scripts/render_ce_replicate_tables.py` prints this page's standard error
  tables from the receipt.
- `scripts/tabulate_ce_internet_uccs.py` and
  `spm_calculator/data/current/ce_internet_ucc_tabulations_2019_2025.json`:
  the CE UCC 690114, 690116 and 270310 figures this page cites, by quarter and
  window, and our in-band home internet over BLS's.
