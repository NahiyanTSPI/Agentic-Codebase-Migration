# QA demo answer key: bugs planted in qa/DTCPAC/job.py

**For the presenter only.** Agents are blocked from reading this folder.
Numbers come from `verify_answer_key.py` on the default synthetic data
(seed 20261203, 20,000 beneficiaries). Re-run it if you regenerate data.

| # | Bug | Where in the code | Realistic because | Stays affected | Agencies with wrong rate | Max rate error |
|---|---|---|---|---|---|---|
| B1 | Stays built with the old 2-day gap rule (`gap > 2`) instead of the updated 14-day rule | `build_stays()` | The DTC-PAC spec changed from 2 to 14 days; old code is copied forward | 381 stays only in PySpark, 100 only in SAS; 248 stay end dates differ | 30 of 30 | 9.4 pts |
| B2 | Follow-up window `date_add(STAY_END, 30)` instead of 31 (window is discharge day + 31 days) | `run()` | Classic "31 days" off-by-one | 6 | 5 | 4.2 pts |
| B3 | Death date taken from the MBSF row of the DISCHARGE year only | `add_bene_info()` | BENE_DEATH_DT is only on the death-year row; December discharge + January death is missed | 5 | 5 | 3.6 pts |
| B4 | Continuous enrollment required through the window end even after death | `enrollment_ok()` | Months after death are not entitled, so decedents are EXCLUDED instead of counted as DEATH failures | 26 | 19 | 5.5 pts |

All four together: 1,799 stays instead of 1,518, every one of the 30 agencies
gets a wrong rate, max error 16.6 percentage points.

With all four fixed: parity PASS on both outputs (so there is no fifth bug).

## How each bug shows up in the aggregate parity report (what the agent sees)

- **B1**: row counts differ (1,518 vs 1,799), many rows only on one side,
  STAY_END and N_CLAIMS mismatches. Points at stay construction.
- **B2**: no row differences; a few DTC_SUCCESS/FAIL_REASON mismatches.
  Points at window boundaries.
- **B3**: only DTC_SUCCESS/FAIL_REASON (5 rows); FAIL_REASON has MORE blanks
  in PySpark (missing failures). Points at death detection.
- **B4**: EXCL_REASON/IN_DENOM mismatches (26) and fewer DEATH failures.
  Points at an exclusion that is too aggressive.

## Scoring the agent (for the slide)
Count a bug as **found** if the agent's findings name the right function or
logic AND the corrected code fixes it (parity on the fixed code). Report it
honestly, for example "found 3 of 4; missed B3 on the first run". A missed
rare bug is a good discussion point: B3 changes only 5 of 1,518 stays.
