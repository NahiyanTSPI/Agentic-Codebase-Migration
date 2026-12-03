/*********************************************************************
 Program : 01_hvldl.sas
 Purpose : Hospice Visits in the Last Days of Life (HVLDL), DEMO VERSION.
           Share of hospice stays ending in death where the patient had an
           RN or MSW visit on at least 2 of the final 3 days of life.
 Spec    : specs/HVLDL/spec.md
 Note    : Simplified logic inspired by the public HQRP measure description.
           NOT the official CMS measure code. Synthetic data only.
 Inputs  : raw.hospice_claims, raw.hospice_revenue
 Outputs : out.hvldl_stays, out.hvldl_provider
*********************************************************************/

%let pstart = '01JAN2024'd;
%let pend   = '31DEC2025'd;

/* Steps 1-2: one row per stay, taken from the FINAL claim
   (latest CLM_THRU_DT, ties broken by highest CLM_ID)                   */
proc sort data=raw.hospice_claims out=work.hc;
  by BENE_ID PRVDR_NUM CLM_HOSPC_START_DT_ID CLM_THRU_DT CLM_ID;
run;

data work.stays;
  set work.hc;
  by BENE_ID PRVDR_NUM CLM_HOSPC_START_DT_ID;
  if last.CLM_HOSPC_START_DT_ID;                  /* final claim of the stay */
  length DSCHRG_STUS_CD $2;
  ELECTION_START = CLM_HOSPC_START_DT_ID;
  STAY_END       = CLM_THRU_DT;
  DSCHRG_STUS_CD = PTNT_DSCHRG_STUS_CD;
  if &pstart <= STAY_END <= &pend;                /* Step 3: period */
  LOS_DAYS = STAY_END - ELECTION_START + 1;       /* Step 4 */
  format ELECTION_START STAY_END yymmdd10.;
  keep BENE_ID PRVDR_NUM ELECTION_START STAY_END DSCHRG_STUS_CD LOS_DAYS;
run;

/* Revenue lines from ALL claims of each stay, last 3 days only
   (the last 3 days can sit on the previous month's claim)              */
proc sql;
  create table work.last3 as
  select s.BENE_ID, s.PRVDR_NUM, s.ELECTION_START,
         r.REV_CNTR, r.REV_CNTR_DT, r.HCPCS_CD
  from work.stays s
       inner join raw.hospice_claims c
         on  c.BENE_ID = s.BENE_ID
         and c.PRVDR_NUM = s.PRVDR_NUM
         and c.CLM_HOSPC_START_DT_ID = s.ELECTION_START
       inner join raw.hospice_revenue r
         on  r.CLM_ID = c.CLM_ID
  where r.REV_CNTR_DT between (s.STAY_END - 2) and s.STAY_END;

  /* HLC = continuous home care / respite / GIP in last 3 days
     VDAYS = distinct DAYS with an RN (055x+G0299) or MSW (056x+G0155) visit */
  create table work.flags as
  select BENE_ID, PRVDR_NUM, ELECTION_START,
         max(case when REV_CNTR in ('0652','0655','0656') then 1 else 0 end) as HLC,
         count(distinct case
                 when (substr(REV_CNTR,1,3) = '055' and HCPCS_CD = 'G0299')
                   or (substr(REV_CNTR,1,3) = '056' and HCPCS_CD = 'G0155')
                 then REV_CNTR_DT else . end)                               as VDAYS
  from work.last3
  group by BENE_ID, PRVDR_NUM, ELECTION_START;

  create table work.hvldl as
  select s.*, coalesce(f.HLC, 0) as HLC, coalesce(f.VDAYS, 0) as VDAYS
  from work.stays s
       left join work.flags f
         on  s.BENE_ID = f.BENE_ID
         and s.PRVDR_NUM = f.PRVDR_NUM
         and s.ELECTION_START = f.ELECTION_START;
quit;

/* Steps 5-8: exclusions (first match wins), denominator, numerator */
data work.hvldl2;
  set work.hvldl;
  length EXCL_REASON $20;
  if DSCHRG_STUS_CD not in ('40','41','42') then EXCL_REASON = 'NOT_DIED';
  else if LOS_DAYS < 3                      then EXCL_REASON = 'LOS_LT_3';
  else if HLC = 1                           then EXCL_REASON = 'HIGH_LEVEL_CARE';
  else EXCL_REASON = '';

  if EXCL_REASON = '' then IN_DENOM = 1; else IN_DENOM = 0;

  if IN_DENOM = 1 then do;
    VISIT_DAYS_LAST3 = VDAYS;
    if VDAYS >= 2 then HVLDL_MET = 1; else HVLDL_MET = 0;
  end;
  else do;
    VISIT_DAYS_LAST3 = .;        /* missing, not 0, for excluded stays */
    HVLDL_MET        = .;
  end;
run;

/* Step 9: outputs */
proc sql;
  create table out.hvldl_stays as
  select BENE_ID, PRVDR_NUM,
         ELECTION_START format=yymmdd10., STAY_END format=yymmdd10.,
         DSCHRG_STUS_CD, LOS_DAYS, EXCL_REASON, IN_DENOM,
         VISIT_DAYS_LAST3, HVLDL_MET
  from work.hvldl2
  order by BENE_ID, PRVDR_NUM, ELECTION_START;

  create table out.hvldl_provider as
  select PRVDR_NUM,
         sum(IN_DENOM)                 as N_DENOM,
         coalesce(sum(HVLDL_MET), 0)   as N_NUMER,
         case when calculated N_DENOM > 0
              then round(calculated N_NUMER / calculated N_DENOM, 0.0001)
              else . end               as HVLDL_RATE
  from out.hvldl_stays
  group by PRVDR_NUM
  order by PRVDR_NUM;
quit;

title "HVLDL demo: results by exclusion reason";
proc freq data=out.hvldl_stays; tables EXCL_REASON*HVLDL_MET / missing norow nocol nopercent; run;
title "HVLDL demo: hospice rates";
proc print data=out.hvldl_provider noobs; run;
title;
