# Spec: HVLDL Hospice Visits in the Last Days of Life (DEMO VERSION)

Source: `legacy/sas/01_hvldl.sas`
Status: approved

> **Demo disclaimer.** Simplified logic inspired by the public HQRP measure
> description (HVLDL, CBE #3645). This is NOT the official CMS measure code.
> Data is fully synthetic.

## Purpose
For each hospice stay that ends in death, check whether the patient received
in-person visits from a registered nurse (RN) or medical social worker (MSW)
on at least 2 of the final 3 days of life. Report the stay-level result and
the rate per hospice.

## Inputs
| alias | source | grain (one row per) | columns used |
|---|---|---|---|
| hospice_claims | raw:hospice_claims | hospice claim (usually one per month) | BENE_ID, CLM_ID, PRVDR_NUM, CLM_FROM_DT, CLM_THRU_DT, CLM_HOSPC_START_DT_ID, PTNT_DSCHRG_STUS_CD |
| hospice_revenue | raw:hospice_revenue | revenue center line | CLM_ID, REV_CNTR, REV_CNTR_DT, HCPCS_CD |

## Outputs
| name | grain (one row per) | keys | columns |
|---|---|---|---|
| hvldl_stays | hospice stay ending in the measurement period | BENE_ID, PRVDR_NUM, ELECTION_START | BENE_ID, PRVDR_NUM, ELECTION_START, STAY_END, DSCHRG_STUS_CD, LOS_DAYS, EXCL_REASON, IN_DENOM, VISIT_DAYS_LAST3, HVLDL_MET |
| hvldl_provider | hospice provider | PRVDR_NUM | PRVDR_NUM, N_DENOM, N_NUMER, HVLDL_RATE |

## Business Logic
1. **Build stays.** A stay is all hospice claims with the same BENE_ID,
   PRVDR_NUM and CLM_HOSPC_START_DT_ID (election start).
   ELECTION_START = CLM_HOSPC_START_DT_ID. STAY_END = max CLM_THRU_DT.
2. **Final claim.** The claim with the latest CLM_THRU_DT (ties: highest CLM_ID).
   DSCHRG_STUS_CD = its PTNT_DSCHRG_STUS_CD.
3. **Measurement period.** Keep stays with STAY_END from 2024-01-01 to 2025-12-31.
4. LOS_DAYS = STAY_END - ELECTION_START + 1.
5. **Exclusions**, first match wins, written to EXCL_REASON:
   1. `NOT_DIED`: DSCHRG_STUS_CD not in ('40','41','42').
   2. `LOS_LT_3`: LOS_DAYS < 3.
   3. `HIGH_LEVEL_CARE`: any revenue line on any claim of the stay with
      REV_CNTR in ('0652','0655','0656') (continuous home care, respite,
      general inpatient) and REV_CNTR_DT between STAY_END - 2 and STAY_END.
6. IN_DENOM = 1 if EXCL_REASON is blank, else 0.
7. For denominator stays only: DEATH_DT = STAY_END. VISIT_DAYS_LAST3 = number
   of DISTINCT REV_CNTR_DT values, across ALL claims of the stay, where
   - (REV_CNTR starts with '055' and HCPCS_CD = 'G0299')  (RN visit), or
   - (REV_CNTR starts with '056' and HCPCS_CD = 'G0155')  (MSW visit),
   - and REV_CNTR_DT between DEATH_DT - 2 and DEATH_DT (inclusive).
8. HVLDL_MET = 1 if VISIT_DAYS_LAST3 >= 2, else 0 (denominator stays only).
   For excluded stays VISIT_DAYS_LAST3 and HVLDL_MET are missing.
9. **Provider rate.** Per PRVDR_NUM over all stays in the period:
   N_DENOM = sum(IN_DENOM), N_NUMER = sum(HVLDL_MET),
   HVLDL_RATE = round(N_NUMER / N_DENOM, 0.0001); missing when N_DENOM = 0.

## SAS Semantics To Preserve
- Revenue and status codes are CHARACTER with leading zeros ('0551', '01'). Never cast to numbers.
- Final claim selection by sort order (SP-01): latest CLM_THRU_DT, ties by CLM_ID.
- Visits are counted across ALL claims of the stay, not only the final claim. The last 3 days can cross a month boundary into the previous claim.
- Distinct visit DAYS, not visits: two visits on one day count once.
- Missing values for excluded stays (SP-05): VISIT_DAYS_LAST3 and HVLDL_MET are missing, not 0.
- Rounding of HVLDL_RATE to 4 decimals (SP-10).

## Edge Cases
- Death on the 1st or 2nd of a month: some of the final 3 days are on the previous month's claim.
- Visit lines dated after STAY_END (after death): outside the window, never count.
- LPN visits (G0300) and aide visits (G0156) do not count; only RN (G0299) and MSW (G0155).
- Two visits on the same day count as one day.
- GIP, CHC or respite earlier in the stay (not in the last 3 days) does NOT exclude.
- A beneficiary with two election periods at the same hospice: two stays; the first ends in a live discharge (NOT_DIED).
- Stays of 1 or 2 days are excluded (LOS_LT_3).

## Acceptance Criteria
- Given the same synthetic input as SAS, When the PySpark job runs, Then parity.py reports PASS for hvldl_stays and hvldl_provider
- Given a death on 2024-03-01 with RN visits on 2024-02-28 and 2024-02-29 only, When the job runs, Then VISIT_DAYS_LAST3 is 2 and HVLDL_MET is 1
- Given RN visits on the death day and the day after death only, When the job runs, Then VISIT_DAYS_LAST3 is 1 and HVLDL_MET is 0
- Given a GIP line dated the day before death, When the job runs, Then EXCL_REASON is HIGH_LEVEL_CARE and IN_DENOM is 0
- Given only LPN and aide visits in the last 3 days, When the job runs, Then HVLDL_MET is 0

## Open Questions
- None for the demo. The official measure uses visit times to drop visits after the time of death; claims here carry dates only.

Approved-by: Nahiyan Bin Noor 2026-12-03
