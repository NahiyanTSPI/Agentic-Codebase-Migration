"""HVLDL: Hospice Visits in the Last Days of Life (DEMO VERSION).

Converted from legacy/sas/01_hvldl.sas
Spec: specs/HVLDL/spec.md

Contract (do not change):
  INPUTS  maps an alias to "raw:<table>" or "<UPSTREAM_PID>:<output>"
  OUTPUTS lists the output names, matching specs/HVLDL/parity.yaml
  run(spark, inputs) is a PURE function: no file or table I/O inside it.
"""
from __future__ import annotations

import datetime as _dt

from pyspark.sql import DataFrame, SparkSession, Window as W
from pyspark.sql import functions as F

INPUTS = {
    "hospice_claims": "raw:hospice_claims",
    "hospice_revenue": "raw:hospice_revenue",
}
OUTPUTS = ["hvldl_stays", "hvldl_provider"]

# SAS: %let pstart = '01JAN2024'd;  %let pend = '31DEC2025'd;
PSTART = _dt.date(2024, 1, 1)
PEND = _dt.date(2025, 12, 31)

STAY_KEYS = ["BENE_ID", "PRVDR_NUM", "ELECTION_START"]


def _keys_match(left: DataFrame, right: DataFrame, pairs):
    """PROC SQL equality: missing = missing is TRUE in SAS, so use null-safe
    equality (SP-05/SP-06) on join keys."""
    cond = None
    for lc, rc in pairs:
        c = left[lc].eqNullSafe(right[rc])
        cond = c if cond is None else (cond & c)
    return cond


def run(spark: SparkSession, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    claims = inputs["hospice_claims"]
    revenue = inputs["hospice_revenue"]

    # SAS: proc sort data=raw.hospice_claims out=work.hc;
    #        by BENE_ID PRVDR_NUM CLM_HOSPC_START_DT_ID CLM_THRU_DT CLM_ID;
    # SAS: data work.stays; set work.hc; by BENE_ID PRVDR_NUM CLM_HOSPC_START_DT_ID;
    #        if last.CLM_HOSPC_START_DT_ID;
    # SP-01: last. after ascending sort = row_number 1 ordered DESCENDING.
    # SAS sorts missing lowest, so in descending order missing goes last.
    w_final = W.partitionBy("BENE_ID", "PRVDR_NUM", "CLM_HOSPC_START_DT_ID").orderBy(
        F.col("CLM_THRU_DT").desc_nulls_last(), F.col("CLM_ID").desc_nulls_last()
    )
    final = (
        claims.withColumn("_rn", F.row_number().over(w_final))
        .filter(F.col("_rn") == 1)
        .drop("_rn")
    )

    # SAS: length DSCHRG_STUS_CD $2;
    #      ELECTION_START = CLM_HOSPC_START_DT_ID; STAY_END = CLM_THRU_DT;
    #      DSCHRG_STUS_CD = PTNT_DSCHRG_STUS_CD;
    stays = final.select(
        "BENE_ID",
        "PRVDR_NUM",
        F.col("CLM_HOSPC_START_DT_ID").alias("ELECTION_START"),
        F.col("CLM_THRU_DT").alias("STAY_END"),
        # $2 length truncates; kept as STRING to preserve leading zeros.
        F.substring(F.col("PTNT_DSCHRG_STUS_CD"), 1, 2).alias("DSCHRG_STUS_CD"),
    )

    # SAS: if &pstart <= STAY_END <= &pend;   (Step 3, AFTER final claim: SP-02)
    # Missing STAY_END fails the comparison in SAS and is dropped (null filter does the same).
    stays = stays.filter(
        (F.col("STAY_END") >= F.lit(PSTART)) & (F.col("STAY_END") <= F.lit(PEND))
    )

    # SAS: LOS_DAYS = STAY_END - ELECTION_START + 1;   (missing if ELECTION_START missing)
    stays = stays.withColumn(
        "LOS_DAYS", F.datediff(F.col("STAY_END"), F.col("ELECTION_START")) + F.lit(1)
    )

    # SAS (proc sql work.last3):
    #   from work.stays s inner join raw.hospice_claims c
    #     on c.BENE_ID = s.BENE_ID and c.PRVDR_NUM = s.PRVDR_NUM
    #    and c.CLM_HOSPC_START_DT_ID = s.ELECTION_START
    #   inner join raw.hospice_revenue r on r.CLM_ID = c.CLM_ID
    #   where r.REV_CNTR_DT between (s.STAY_END - 2) and s.STAY_END;
    # ALL claims of the stay, not only the final claim.
    s = stays.select(*STAY_KEYS, "STAY_END").alias("s")
    c = claims.select(
        F.col("BENE_ID").alias("C_BENE_ID"),
        F.col("PRVDR_NUM").alias("C_PRVDR_NUM"),
        F.col("CLM_HOSPC_START_DT_ID").alias("C_START"),
        F.col("CLM_ID").alias("C_CLM_ID"),
    )
    r = revenue.select(
        F.col("CLM_ID").alias("R_CLM_ID"), "REV_CNTR", "REV_CNTR_DT", "HCPCS_CD"
    )
    sc = s.join(
        c,
        _keys_match(
            s, c,
            [("BENE_ID", "C_BENE_ID"), ("PRVDR_NUM", "C_PRVDR_NUM"), ("ELECTION_START", "C_START")],
        ),
        "inner",
    )
    last3 = sc.join(r, sc["C_CLM_ID"].eqNullSafe(r["R_CLM_ID"]), "inner").filter(
        (F.col("REV_CNTR_DT") >= F.date_sub(F.col("STAY_END"), 2))
        & (F.col("REV_CNTR_DT") <= F.col("STAY_END"))
    )

    # SAS (proc sql work.flags):
    #   max(case when REV_CNTR in ('0652','0655','0656') then 1 else 0 end) as HLC,
    #   count(distinct case when (substr(REV_CNTR,1,3)='055' and HCPCS_CD='G0299')
    #                        or (substr(REV_CNTR,1,3)='056' and HCPCS_CD='G0155')
    #                       then REV_CNTR_DT else . end) as VDAYS
    #   group by BENE_ID, PRVDR_NUM, ELECTION_START;
    rev3 = F.substring(F.col("REV_CNTR"), 1, 3)
    is_visit = ((rev3 == "055") & (F.col("HCPCS_CD") == "G0299")) | (
        (rev3 == "056") & (F.col("HCPCS_CD") == "G0155")
    )
    is_hlc = F.col("REV_CNTR").isin("0652", "0655", "0656")
    flags = last3.groupBy(*STAY_KEYS).agg(
        F.max(F.when(F.coalesce(is_hlc, F.lit(False)), 1).otherwise(0)).alias("HLC"),
        # count(distinct ...) ignores missing; countDistinct ignores null.
        F.countDistinct(
            F.when(F.coalesce(is_visit, F.lit(False)), F.col("REV_CNTR_DT"))
        ).alias("VDAYS"),
    )

    # SAS (proc sql work.hvldl):
    #   select s.*, coalesce(f.HLC,0) as HLC, coalesce(f.VDAYS,0) as VDAYS
    #   from work.stays s left join work.flags f on (stay keys)
    f = flags.select(
        F.col("BENE_ID").alias("F_BENE_ID"),
        F.col("PRVDR_NUM").alias("F_PRVDR_NUM"),
        F.col("ELECTION_START").alias("F_START"),
        "HLC",
        "VDAYS",
    )
    hvldl = stays.join(
        f,
        _keys_match(
            stays, f,
            [("BENE_ID", "F_BENE_ID"), ("PRVDR_NUM", "F_PRVDR_NUM"), ("ELECTION_START", "F_START")],
        ),
        "left",
    ).select(
        stays["*"],
        F.coalesce(F.col("HLC"), F.lit(0)).alias("HLC"),
        F.coalesce(F.col("VDAYS"), F.lit(0)).alias("VDAYS"),
    )

    # SAS: if DSCHRG_STUS_CD not in ('40','41','42') then EXCL_REASON = 'NOT_DIED';
    #      else if LOS_DAYS < 3 then EXCL_REASON = 'LOS_LT_3';
    #      else if HLC = 1 then EXCL_REASON = 'HIGH_LEVEL_CARE';
    #      else EXCL_REASON = '';
    # SP-05/SP-06: missing status is "not in" the list -> NOT_DIED;
    # missing LOS_DAYS is smaller than 3 in SAS -> LOS_LT_3.
    not_died = F.col("DSCHRG_STUS_CD").isNull() | (
        ~F.rtrim(F.col("DSCHRG_STUS_CD")).isin("40", "41", "42")
    )
    los_lt_3 = F.col("LOS_DAYS").isNull() | (F.col("LOS_DAYS") < 3)
    hvldl = hvldl.withColumn(
        "EXCL_REASON",
        F.when(not_died, F.lit("NOT_DIED"))
        .when(los_lt_3, F.lit("LOS_LT_3"))
        .when(F.col("HLC") == 1, F.lit("HIGH_LEVEL_CARE"))
        .otherwise(F.lit("")),
    )

    # SAS: if EXCL_REASON = '' then IN_DENOM = 1; else IN_DENOM = 0;
    hvldl = hvldl.withColumn(
        "IN_DENOM", F.when(F.col("EXCL_REASON") == "", 1).otherwise(0)
    )

    # SAS: if IN_DENOM = 1 then do; VISIT_DAYS_LAST3 = VDAYS;
    #        if VDAYS >= 2 then HVLDL_MET = 1; else HVLDL_MET = 0; end;
    #      else do; VISIT_DAYS_LAST3 = .; HVLDL_MET = .; end;
    in_denom = F.col("IN_DENOM") == 1
    hvldl = hvldl.withColumn(
        "VISIT_DAYS_LAST3", F.when(in_denom, F.col("VDAYS").cast("int"))
    ).withColumn(
        "HVLDL_MET",
        F.when(in_denom, F.when(F.col("VDAYS") >= 2, 1).otherwise(0)),
    )

    # SAS: create table out.hvldl_stays as select BENE_ID, PRVDR_NUM, ELECTION_START,
    #        STAY_END, DSCHRG_STUS_CD, LOS_DAYS, EXCL_REASON, IN_DENOM,
    #        VISIT_DAYS_LAST3, HVLDL_MET ... order by BENE_ID, PRVDR_NUM, ELECTION_START;
    hvldl_stays = hvldl.select(
        "BENE_ID",
        "PRVDR_NUM",
        "ELECTION_START",
        "STAY_END",
        "DSCHRG_STUS_CD",
        F.col("LOS_DAYS").cast("int").alias("LOS_DAYS"),
        "EXCL_REASON",
        F.col("IN_DENOM").cast("int").alias("IN_DENOM"),
        F.col("VISIT_DAYS_LAST3").cast("int").alias("VISIT_DAYS_LAST3"),
        F.col("HVLDL_MET").cast("int").alias("HVLDL_MET"),
    ).orderBy(
        F.col("BENE_ID").asc_nulls_first(),
        F.col("PRVDR_NUM").asc_nulls_first(),
        F.col("ELECTION_START").asc_nulls_first(),
    )

    # SAS: create table out.hvldl_provider as select PRVDR_NUM,
    #        sum(IN_DENOM) as N_DENOM, coalesce(sum(HVLDL_MET),0) as N_NUMER,
    #        case when calculated N_DENOM > 0
    #             then round(calculated N_NUMER / calculated N_DENOM, 0.0001)
    #             else . end as HVLDL_RATE
    #      from out.hvldl_stays group by PRVDR_NUM order by PRVDR_NUM;
    prov = hvldl_stays.groupBy("PRVDR_NUM").agg(
        F.sum("IN_DENOM").cast("long").alias("N_DENOM"),
        F.coalesce(F.sum("HVLDL_MET"), F.lit(0)).cast("long").alias("N_NUMER"),
    )
    # SP-10: SAS round() is half away from zero; use DECIMAL arithmetic
    # (HALF_UP on decimals) rather than double rounding.
    ratio = F.col("N_NUMER").cast("decimal(20,0)") / F.col("N_DENOM").cast("decimal(20,0)")
    hvldl_provider = prov.select(
        "PRVDR_NUM",
        "N_DENOM",
        "N_NUMER",
        F.when(
            F.col("N_DENOM") > 0, F.round(ratio, 4).cast("double")
        ).alias("HVLDL_RATE"),
    ).orderBy(F.col("PRVDR_NUM").asc_nulls_first())

    return {"hvldl_stays": hvldl_stays, "hvldl_provider": hvldl_provider}
