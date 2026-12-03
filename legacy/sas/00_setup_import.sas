/*********************************************************************
 Program : 00_setup_import.sas
 Purpose : Read the synthetic RIF-style CSV files into SAS datasets.
 Run     : FIRST. Edit &root below to the folder where you unzipped the repo.
           Forward slashes work on Windows SAS too.
 Output  : library RAW (SAS datasets), library OUT (results, empty)
 Data    : 100% synthetic. No real beneficiaries.
*********************************************************************/

%let root = C:/Users/YOURNAME/agentic-demo;   /* <-- EDIT THIS */

options dlcreatedir;                  /* create folders if they do not exist */
libname raw "&root/sas_lib/raw";
libname out "&root/sas_lib/out";

/* ---------------- MBSF: one row per beneficiary per year ---------------- */
data raw.mbsf;
  infile "&root/data/input/mbsf.csv" dsd firstobs=2 truncover lrecl=32767;
  length BENE_ID $11 BENE_SEX_IDENT_CD $1 STATE_CODE $2
         MDCR_ENTLMT_BUYIN_IND_01-MDCR_ENTLMT_BUYIN_IND_12 $1
         HMO_IND_01-HMO_IND_12 $1;
  informat BENE_BIRTH_DT BENE_DEATH_DT yymmdd10.;
  format   BENE_BIRTH_DT BENE_DEATH_DT yymmdd10.;
  input BENE_ENROLLMT_REF_YR BENE_ID $ BENE_BIRTH_DT BENE_DEATH_DT
        BENE_SEX_IDENT_CD $ STATE_CODE $
        MDCR_ENTLMT_BUYIN_IND_01-MDCR_ENTLMT_BUYIN_IND_12
        HMO_IND_01-HMO_IND_12;
run;

/* ---------------- Hospice claims (Part A) ---------------- */
data raw.hospice_claims;
  infile "&root/data/input/hospice_claims.csv" dsd firstobs=2 truncover;
  length CLM_ID $10 BENE_ID $11 PRVDR_NUM $6 PTNT_DSCHRG_STUS_CD $2;
  informat CLM_FROM_DT CLM_THRU_DT CLM_HOSPC_START_DT_ID NCH_BENE_DSCHRG_DT yymmdd10.;
  format   CLM_FROM_DT CLM_THRU_DT CLM_HOSPC_START_DT_ID NCH_BENE_DSCHRG_DT yymmdd10.;
  input CLM_ID $ BENE_ID $ PRVDR_NUM $ CLM_FROM_DT CLM_THRU_DT
        CLM_HOSPC_START_DT_ID NCH_BENE_DSCHRG_DT PTNT_DSCHRG_STUS_CD $ CLM_PMT_AMT;
run;

/* ---------------- Hospice revenue center lines ---------------- */
data raw.hospice_revenue;
  infile "&root/data/input/hospice_revenue.csv" dsd firstobs=2 truncover;
  length CLM_ID $10 BENE_ID $11 REV_CNTR $4 HCPCS_CD $5;
  informat REV_CNTR_DT yymmdd10.;
  format   REV_CNTR_DT yymmdd10.;
  input CLM_ID $ BENE_ID $ CLM_LINE_NUM REV_CNTR $ REV_CNTR_DT HCPCS_CD $ REV_CNTR_UNIT_CNT;
run;

/* ---------------- Home health claims (Part A) ---------------- */
data raw.hha_claims;
  infile "&root/data/input/hha_claims.csv" dsd firstobs=2 truncover;
  length CLM_ID $10 BENE_ID $11 PRVDR_NUM $6 PTNT_DSCHRG_STUS_CD $2;
  informat CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT yymmdd10.;
  format   CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT yymmdd10.;
  input CLM_ID $ BENE_ID $ PRVDR_NUM $ CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT
        PTNT_DSCHRG_STUS_CD $ CLM_PMT_AMT;
run;

/* ---------------- Inpatient claims (Part A, short-term + LTCH) ---------------- */
data raw.inpatient_claims;
  infile "&root/data/input/inpatient_claims.csv" dsd firstobs=2 truncover;
  length CLM_ID $10 BENE_ID $11 PRVDR_NUM $6 CLM_IP_ADMSN_TYPE_CD $1
         PRNCPAL_DGNS_CD $7 CLM_DRG_CD $3 PTNT_DSCHRG_STUS_CD $2;
  informat CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT NCH_BENE_DSCHRG_DT yymmdd10.;
  format   CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT NCH_BENE_DSCHRG_DT yymmdd10.;
  input CLM_ID $ BENE_ID $ PRVDR_NUM $ CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT
        NCH_BENE_DSCHRG_DT CLM_IP_ADMSN_TYPE_CD $ PRNCPAL_DGNS_CD $ CLM_DRG_CD $
        PTNT_DSCHRG_STUS_CD $ CLM_PMT_AMT;
run;

/* ---------------- SNF claims (Part A) ---------------- */
data raw.snf_claims;
  infile "&root/data/input/snf_claims.csv" dsd firstobs=2 truncover;
  length CLM_ID $10 BENE_ID $11 PRVDR_NUM $6 PTNT_DSCHRG_STUS_CD $2;
  informat CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT NCH_BENE_DSCHRG_DT yymmdd10.;
  format   CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT NCH_BENE_DSCHRG_DT yymmdd10.;
  input CLM_ID $ BENE_ID $ PRVDR_NUM $ CLM_FROM_DT CLM_THRU_DT CLM_ADMSN_DT
        NCH_BENE_DSCHRG_DT PTNT_DSCHRG_STUS_CD $ CLM_PMT_AMT;
run;

/* Quick sanity check: row counts should match the CSV row counts in docs/RUN_SAS.md */
proc sql;
  title "Row counts after import";
  select 'mbsf' as table, count(*) as rows from raw.mbsf
  union all select 'hospice_claims',   count(*) from raw.hospice_claims
  union all select 'hospice_revenue',  count(*) from raw.hospice_revenue
  union all select 'hha_claims',       count(*) from raw.hha_claims
  union all select 'inpatient_claims', count(*) from raw.inpatient_claims
  union all select 'snf_claims',       count(*) from raw.snf_claims;
  title;
quit;
