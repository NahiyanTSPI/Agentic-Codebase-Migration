/*********************************************************************
 Program : 02_dtc_pac.sas
 Purpose : Home Health Discharge to Community (DTC-PAC), DEMO VERSION,
           observed (unadjusted) rate per home health agency.
 Spec    : specs/DTCPAC/spec.md
 Note    : Simplified logic inspired by the public HH DTC-PAC technical
           specification. NOT the official CMS measure code: no risk
           adjustment, no planned readmission algorithm, FFS only.
           Synthetic data only.
 Inputs  : raw.hha_claims, raw.inpatient_claims, raw.snf_claims,
           raw.hospice_claims, raw.mbsf
 Outputs : out.dtcpac_stays, out.dtcpac_provider
*********************************************************************/

%let pstart = '01JAN2024'd;
%let pend   = '30NOV2025'd;
%let gap    = 14;          /* days between claims that start a new stay */

/* Step 1: build stays. New stay at the first claim for a bene + agency,
   or when DAYS_BETWEEN (from date minus previous thru date) >= &gap.   */
proc sort data=raw.hha_claims out=work.hh;
  by BENE_ID PRVDR_NUM CLM_FROM_DT CLM_THRU_DT CLM_ID;
run;

data work.hh_stayno;
  set work.hh;
  by BENE_ID PRVDR_NUM;
  prev_thru = lag(CLM_THRU_DT);               /* LAG runs on EVERY row */
  if first.PRVDR_NUM then DAYS_BETWEEN = .;
  else DAYS_BETWEEN = CLM_FROM_DT - prev_thru;
  if first.PRVDR_NUM or DAYS_BETWEEN >= &gap then STAY_NO + 1;   /* sum stmt = retained */
  drop prev_thru;
run;

/* Step 2: stay dates and the status on the final claim */
proc sql;
  create table work.stay_dates as
  select STAY_NO, BENE_ID, PRVDR_NUM,
         min(CLM_FROM_DT) as STAY_START format=yymmdd10.,
         max(CLM_THRU_DT) as STAY_END   format=yymmdd10.,
         count(*)         as N_CLAIMS
  from work.hh_stayno
  group by STAY_NO, BENE_ID, PRVDR_NUM;
quit;

proc sort data=work.hh_stayno out=work.hh_fin;
  by STAY_NO CLM_THRU_DT CLM_ID;
run;

data work.stay_status;
  set work.hh_fin;
  by STAY_NO;
  if last.STAY_NO;
  length DSCHRG_STUS_CD $2;
  DSCHRG_STUS_CD = PTNT_DSCHRG_STUS_CD;
  keep STAY_NO DSCHRG_STUS_CD;
run;

/* Step 4: beneficiary facts across ALL MBSF years.
   The death date is only on the death-year row, so take MAX over years. */
proc sql;
  create table work.bene as
  select BENE_ID,
         min(BENE_BIRTH_DT) as BIRTH format=yymmdd10.,
         max(BENE_DEATH_DT) as DEATH format=yymmdd10.
  from raw.mbsf
  group by BENE_ID;

  /* Step 3 + 5: measurement period and window end */
  create table work.stays as
  select d.STAY_NO, d.BENE_ID, d.PRVDR_NUM, d.STAY_START, d.STAY_END, d.N_CLAIMS,
         s.DSCHRG_STUS_CD, b.BIRTH, b.DEATH,
         d.STAY_END + 31 as WIN_END format=yymmdd10.
  from work.stay_dates d
       inner join work.stay_status s on d.STAY_NO = s.STAY_NO
       left  join work.bene b        on d.BENE_ID = b.BENE_ID
  where d.STAY_END between &pstart and &pend;
quit;

data work.stays;
  set work.stays;
  /* completed years: subtract 1 if the birthday has not happened yet */
  AGE_AT_START = year(STAY_START) - year(BIRTH);
  if month(STAY_START)*100 + day(STAY_START) < month(BIRTH)*100 + day(BIRTH)
    then AGE_AT_START = AGE_AT_START - 1;
run;

/* Exclusion 7: continuous FFS Part A and B enrollment.
   Qualifying months: buy-in '3' or 'C' and HMO_IND '0'.               */
data work.enr_ok;
  set raw.mbsf;
  array bi{12} MDCR_ENTLMT_BUYIN_IND_01-MDCR_ENTLMT_BUYIN_IND_12;
  array hm{12} HMO_IND_01-HMO_IND_12;
  do m = 1 to 12;
    if bi{m} in ('3','C') and hm{m} = '0' then do;
      MIDX = BENE_ENROLLMT_REF_YR*12 + m - 1;   /* month index */
      output;
    end;
  end;
  keep BENE_ID MIDX;
run;

data work.req;
  set work.stays;
  /* enrollment is required only until death. NOTE: in SAS a missing DEATH
     is smaller than any date, so test for missing FIRST.                */
  if not missing(DEATH) and DEATH < WIN_END then ENR_END = DEATH;
  else ENR_END = WIN_END;
  M_FROM = year(STAY_START - 90)*12 + month(STAY_START - 90) - 1;
  M_TO   = year(ENR_END)*12 + month(ENR_END) - 1;
  keep STAY_NO BENE_ID M_FROM M_TO;
run;

proc sql;
  create table work.enr_chk as
  select r.STAY_NO, r.M_FROM, r.M_TO,
         (r.M_TO - r.M_FROM + 1)    as N_REQ,
         count(distinct e.MIDX)     as N_OK
  from work.req r
       left join work.enr_ok e
         on  r.BENE_ID = e.BENE_ID
         and e.MIDX between r.M_FROM and r.M_TO
  group by r.STAY_NO, r.M_FROM, r.M_TO;

  /* Events in the window STAY_END .. WIN_END (inclusive) */
  create table work.ev_hosp as
  select distinct s.STAY_NO
  from work.stays s inner join raw.hospice_claims h on s.BENE_ID = h.BENE_ID
  where h.CLM_HOSPC_START_DT_ID between s.STAY_END and s.WIN_END;

  create table work.ev_unpl as
  select distinct s.STAY_NO
  from work.stays s inner join raw.inpatient_claims i on s.BENE_ID = i.BENE_ID
  where i.CLM_ADMSN_DT between s.STAY_END and s.WIN_END
    and i.CLM_IP_ADMSN_TYPE_CD ne '3';             /* '3' elective = planned */

  create table work.ev_snf as
  select distinct s.STAY_NO
  from work.stays s inner join raw.snf_claims n on s.BENE_ID = n.BENE_ID
  where n.CLM_ADMSN_DT between s.STAY_END and s.WIN_END;

  create table work.dtc as
  select s.*,
         case when c.N_OK = c.N_REQ        then 1 else 0 end as CONT_ENR,
         case when h.STAY_NO is not null   then 1 else 0 end as HOSP_WIN,
         case when u.STAY_NO is not null   then 1 else 0 end as UNPL,
         case when n.STAY_NO is not null   then 1 else 0 end as SNF
  from work.stays s
       left join work.enr_chk c on s.STAY_NO = c.STAY_NO
       left join work.ev_hosp h on s.STAY_NO = h.STAY_NO
       left join work.ev_unpl u on s.STAY_NO = u.STAY_NO
       left join work.ev_snf  n on s.STAY_NO = n.STAY_NO;
quit;

/* Steps 6-8: exclusions, then outcome (first match wins) */
data work.dtc2;
  set work.dtc;
  length EXCL_REASON FAIL_REASON $20;
  if AGE_AT_START < 18                       then EXCL_REASON = 'UNDER_18';
  else if DSCHRG_STUS_CD = '07'              then EXCL_REASON = 'AMA';
  else if DSCHRG_STUS_CD = '65'              then EXCL_REASON = 'PSYCH';
  else if DSCHRG_STUS_CD in ('50','51')      then EXCL_REASON = 'HOSPICE_DISCH';
  else if DSCHRG_STUS_CD = '06'              then EXCL_REASON = 'TRANSFER_HHA';
  else if HOSP_WIN = 1                       then EXCL_REASON = 'HOSPICE_IN_WINDOW';
  else if CONT_ENR = 0                       then EXCL_REASON = 'NOT_CONT_ENROLLED';
  else EXCL_REASON = '';

  if EXCL_REASON = '' then IN_DENOM = 1; else IN_DENOM = 0;

  FAIL_REASON = '';
  if IN_DENOM = 1 then do;
    if DSCHRG_STUS_CD not in ('01','30','81') then FAIL_REASON = 'NOT_COMMUNITY';
    else if UNPL = 1                          then FAIL_REASON = 'UNPLANNED_ADMIT';
    else if SNF = 1                           then FAIL_REASON = 'SNF_ADMIT';
    else if not missing(DEATH) and STAY_END <= DEATH <= WIN_END
                                              then FAIL_REASON = 'DEATH';
    if FAIL_REASON = '' then DTC_SUCCESS = 1; else DTC_SUCCESS = 0;
  end;
  else DTC_SUCCESS = .;
run;

/* Step 9: outputs */
proc sql;
  create table out.dtcpac_stays as
  select BENE_ID, PRVDR_NUM,
         STAY_START format=yymmdd10., STAY_END format=yymmdd10.,
         N_CLAIMS, DSCHRG_STUS_CD, AGE_AT_START,
         EXCL_REASON, IN_DENOM, DTC_SUCCESS, FAIL_REASON
  from work.dtc2
  order by BENE_ID, PRVDR_NUM, STAY_START;

  create table out.dtcpac_provider as
  select PRVDR_NUM,
         sum(IN_DENOM)                  as N_DENOM,
         coalesce(sum(DTC_SUCCESS), 0)  as N_DTC,
         case when calculated N_DENOM > 0
              then round(calculated N_DTC / calculated N_DENOM, 0.0001)
              else . end                as OBS_DTC_RATE
  from out.dtcpac_stays
  group by PRVDR_NUM
  order by PRVDR_NUM;
quit;

title "DTC-PAC demo: exclusions and failures";
proc freq data=out.dtcpac_stays; tables EXCL_REASON FAIL_REASON / missing; run;
title "DTC-PAC demo: observed agency rates";
proc print data=out.dtcpac_provider noobs; run;
title;
