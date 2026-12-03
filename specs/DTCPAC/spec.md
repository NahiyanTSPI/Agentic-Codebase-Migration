# Spec: DTCPAC Home Health Discharge to Community (DEMO VERSION, observed rate)

Source: `legacy/sas/02_dtc_pac.sas`
Status: approved

> **Demo disclaimer.** Simplified logic inspired by the public HH DTC-PAC
> technical specification (updated FFS and MA version). This is NOT the
> official CMS measure code: no risk adjustment, no planned-readmission
> algorithm, no potentially preventable within-stay events, FFS only.
> Data is fully synthetic.

## Purpose
For each home health (HH) stay, decide whether the patient was discharged to
the community and stayed there: no unplanned hospital or LTCH admission, no
SNF admission, and alive, during the day of discharge plus 31 days.
Report the stay-level result and the observed (unadjusted) rate per agency.

## Inputs
| alias | source | grain (one row per) | columns used |
|---|---|---|---|
| hha_claims | raw:hha_claims | HH claim (30-day period) | BENE_ID, CLM_ID, PRVDR_NUM, CLM_FROM_DT, CLM_THRU_DT, PTNT_DSCHRG_STUS_CD |
| inpatient_claims | raw:inpatient_claims | inpatient stay | BENE_ID, PRVDR_NUM, CLM_ADMSN_DT, CLM_IP_ADMSN_TYPE_CD |
| snf_claims | raw:snf_claims | SNF stay | BENE_ID, CLM_ADMSN_DT |
| hospice_claims | raw:hospice_claims | hospice claim | BENE_ID, CLM_HOSPC_START_DT_ID |
| mbsf | raw:mbsf | beneficiary-year | BENE_ENROLLMT_REF_YR, BENE_ID, BENE_BIRTH_DT, BENE_DEATH_DT, MDCR_ENTLMT_BUYIN_IND_01..12, HMO_IND_01..12 |

## Outputs
| name | grain (one row per) | keys | columns |
|---|---|---|---|
| dtcpac_stays | HH stay ending in the measurement period | BENE_ID, PRVDR_NUM, STAY_START | BENE_ID, PRVDR_NUM, STAY_START, STAY_END, N_CLAIMS, DSCHRG_STUS_CD, AGE_AT_START, EXCL_REASON, IN_DENOM, DTC_SUCCESS, FAIL_REASON |
| dtcpac_provider | home health agency | PRVDR_NUM | PRVDR_NUM, N_DENOM, N_DTC, OBS_DTC_RATE |

## Business Logic
1. **Build stays.** Sort HH claims by BENE_ID, PRVDR_NUM, CLM_FROM_DT, CLM_THRU_DT, CLM_ID.
   Within the same BENE_ID and PRVDR_NUM, DAYS_BETWEEN = CLM_FROM_DT minus the
   previous claim's CLM_THRU_DT. A claim starts a NEW stay if it is the first
   claim for that BENE_ID + PRVDR_NUM or DAYS_BETWEEN >= 14. Otherwise it joins
   the current stay. (14-day rule from the updated DTC-PAC specification.)
2. STAY_START = min CLM_FROM_DT, STAY_END = max CLM_THRU_DT (= discharge date D),
   N_CLAIMS = number of claims. DSCHRG_STUS_CD = status on the claim with the
   latest CLM_THRU_DT (ties: highest CLM_ID).
3. **Measurement period.** Keep stays with STAY_END from 2024-01-01 to 2025-11-30.
4. **Beneficiary facts from MBSF.** BENE_BIRTH_DT is the same on every row.
   BENE_DEATH_DT appears ONLY on the row for the year of death: take the
   non-missing value across ALL years. AGE_AT_START = completed years at
   STAY_START (subtract 1 if the birthday has not occurred yet that year).
5. **Window.** WIN_END = STAY_END + 31. The post-discharge window is
   STAY_END through WIN_END, inclusive (32 calendar days).
6. **Exclusions**, first match wins, written to EXCL_REASON:
   1. `UNDER_18`: AGE_AT_START < 18.
   2. `AMA`: DSCHRG_STUS_CD = '07'.
   3. `PSYCH`: DSCHRG_STUS_CD = '65'.
   4. `HOSPICE_DISCH`: DSCHRG_STUS_CD in ('50','51').
   5. `TRANSFER_HHA`: DSCHRG_STUS_CD = '06'.
   6. `HOSPICE_IN_WINDOW`: any hospice claim for the beneficiary with
      CLM_HOSPC_START_DT_ID between STAY_END and WIN_END.
   7. `NOT_CONT_ENROLLED`: the beneficiary is not enrolled in FFS Parts A and B
      in EVERY month from the month of (STAY_START - 90) through the month of
      min(WIN_END, BENE_DEATH_DT). A month counts only if an MBSF row exists
      for that year and MDCR_ENTLMT_BUYIN_IND_mm in ('3','C') and HMO_IND_mm = '0'.
      (Enrollment stops at death: a patient who dies in the window is NOT
      excluded for missing months after death.)
7. IN_DENOM = 1 if EXCL_REASON is blank, else 0.
8. **Outcome** for denominator stays, first failure wins, written to FAIL_REASON:
   1. `NOT_COMMUNITY`: DSCHRG_STUS_CD not in ('01','30','81').
   2. `UNPLANNED_ADMIT`: any inpatient claim (short-term or LTCH) with
      CLM_ADMSN_DT between STAY_END and WIN_END and CLM_IP_ADMSN_TYPE_CD
      not equal to '3' (elective = planned in this demo).
   3. `SNF_ADMIT`: any SNF claim with CLM_ADMSN_DT between STAY_END and WIN_END.
   4. `DEATH`: BENE_DEATH_DT between STAY_END and WIN_END.
   DTC_SUCCESS = 1 if no failure, else 0. Missing for excluded stays.
9. **Agency rate.** Per PRVDR_NUM over all stays in the period:
   N_DENOM = sum(IN_DENOM), N_DTC = sum(DTC_SUCCESS),
   OBS_DTC_RATE = round(N_DTC / N_DENOM, 0.0001); missing when N_DENOM = 0.

## SAS Semantics To Preserve
- Stay grouping is a BY-group with RETAIN and LAG of CLM_THRU_DT (SP-01, SP-03, SP-09).
- Death date only on the death-year MBSF row: look across all years.
- Windows are inclusive on both ends; day 31 after discharge is IN the window.
- Missing death date means alive (SP-05): comparisons must not turn missing into a failure.
- Status and enrollment codes are CHARACTER ('01', '3', 'C').
- Rounding to 4 decimals (SP-10).

## Edge Cases
- Gaps of 2 to 13 days between claims stay in ONE stay; exactly 14 days starts a new stay.
- Unplanned admission on day 31 (counts) vs. day 32 (does not count).
- Discharge in late December, death in January of the next year (death on the next year's MBSF row).
- Death inside the window: a failure (DEATH), not an enrollment exclusion.
- Elective (type '3') admission in the window does not count against the agency.
- Switch to Medicare Advantage within 90 days before the stay: NOT_CONT_ENROLLED.
- Discharge to hospice ('50'/'51') vs. home discharge followed by a hospice election in the window: both excluded, with different reasons.

## Acceptance Criteria
- Given the same synthetic input as SAS, When the PySpark job runs, Then parity.py reports PASS for dtcpac_stays and dtcpac_provider
- Given two claims separated by 10 days at the same agency, When the job runs, Then they form one stay with N_CLAIMS 2
- Given an unplanned admission exactly 31 days after discharge, When the job runs, Then FAIL_REASON is UNPLANNED_ADMIT
- Given a discharge on 2024-12-20 and death on 2025-01-10, When the job runs, Then FAIL_REASON is DEATH and the stay is in the denominator
- Given a beneficiary with no death date and no admissions, discharged home, When the job runs, Then DTC_SUCCESS is 1

## Open Questions
- None for the demo.

Approved-by: Nahiyan Bin Noor 2026-12-03
