"""DTC-PAC (demo version) in PySpark, written by an analyst for QA review.

This is the "programmer 1" version in a double-programming QA process.
It is the code under review in the Agentic QA demo. It runs, produces
plausible numbers, and looks reasonable. Is it right?

Spec: specs/DTCPAC/spec.md
"""
from __future__ import annotations

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

INPUTS = {
    "hha_claims": "raw:hha_claims",
    "inpatient_claims": "raw:inpatient_claims",
    "snf_claims": "raw:snf_claims",
    "hospice_claims": "raw:hospice_claims",
    "mbsf": "raw:mbsf",
}
OUTPUTS = ["dtcpac_stays", "dtcpac_provider"]

PERIOD_START = "2024-01-01"
PERIOD_END = "2025-11-30"
KEYS = ["BENE_ID", "PRVDR_NUM", "STAY_START"]


def build_stays(hh: DataFrame) -> DataFrame:
    # group consecutive claims for the same bene and agency into a stay
    w = Window.partitionBy("BENE_ID", "PRVDR_NUM").orderBy("CLM_FROM_DT", "CLM_THRU_DT", "CLM_ID")
    hh = hh.withColumn("prev_thru", F.lag("CLM_THRU_DT").over(w))
    hh = hh.withColumn("gap", F.datediff("CLM_FROM_DT", "prev_thru"))
    # QA FIX 1 (spec step 1, SP-16): new stay when first claim or DAYS_BETWEEN >= 14
    # (analyst had `gap > 2`). First claim detected by row_number, not by a null lag.
    hh = hh.withColumn("_rn", F.row_number().over(w))
    hh = hh.withColumn("new_stay", F.when((F.col("_rn") == 1) | (F.col("gap") >= 14), 1).otherwise(0))
    hh = hh.withColumn("stay_no", F.sum("new_stay").over(w.rowsBetween(Window.unboundedPreceding, 0)))

    last = Window.partitionBy("BENE_ID", "PRVDR_NUM", "stay_no").orderBy(
        F.col("CLM_THRU_DT").desc(), F.col("CLM_ID").desc())
    status = (hh.withColumn("rn", F.row_number().over(last)).filter("rn = 1")
                .select("BENE_ID", "PRVDR_NUM", "stay_no",
                        F.col("PTNT_DSCHRG_STUS_CD").alias("DSCHRG_STUS_CD")))
    stays = (hh.groupBy("BENE_ID", "PRVDR_NUM", "stay_no")
               .agg(F.min("CLM_FROM_DT").alias("STAY_START"),
                    F.max("CLM_THRU_DT").alias("STAY_END"),
                    F.count("*").alias("N_CLAIMS"))
               .join(status, ["BENE_ID", "PRVDR_NUM", "stay_no"]))
    return stays.filter(F.col("STAY_END").between(PERIOD_START, PERIOD_END))


def add_bene_info(stays: DataFrame, mb: DataFrame) -> DataFrame:
    # QA FIX 3 (spec step 4, SP-17): beneficiary facts across ALL MBSF years.
    # Death date is only on the death-year row, so take the non-missing value
    # (max) over every year; birth date = min over years. The analyst joined only
    # the discharge-year row, which drops a January death after a December discharge.
    bene = mb.groupBy("BENE_ID").agg(F.min("BENE_BIRTH_DT").alias("BIRTH"),
                                     F.max("BENE_DEATH_DT").alias("DEATH"))
    stays = stays.join(bene, "BENE_ID", "left")
    # LATENT L1 (spec step 4, SP-07): completed years = year diff minus 1 if the
    # birthday (month*100+day) has not occurred yet. months_between() is
    # day-fraction based and treats month-ends specially (e.g. born Feb 29,
    # STAY_START Feb 28 of a non-leap year gives 18 instead of SAS's 17).
    md = lambda c: F.month(c) * 100 + F.dayofmonth(c)
    age = (F.year("STAY_START") - F.year("BIRTH")
           - F.when(md("STAY_START") < md("BIRTH"), 1).otherwise(0))
    return stays.withColumn("AGE_AT_START", age.cast("int"))


def enrollment_ok(stays: DataFrame, mb: DataFrame) -> DataFrame:
    # FFS A+B (buy-in 3 or C, HMO 0) every month from 90 days before admission
    # through the end of the 31-day follow-up window
    rows = []
    for m in range(1, 13):
        rows.append(mb.select("BENE_ID", F.col("BENE_ENROLLMT_REF_YR").alias("YR"), F.lit(m).alias("MO"),
                              F.col(f"MDCR_ENTLMT_BUYIN_IND_{m:02d}").alias("BUYIN"),
                              F.col(f"HMO_IND_{m:02d}").alias("HMO")))
    months = rows[0]
    for r in rows[1:]:
        months = months.unionByName(r)
    good = (months.filter(F.col("BUYIN").isin("3", "C") & (F.col("HMO") == "0"))
                  .select("BENE_ID", (F.col("YR") * 12 + F.col("MO")).alias("MI")))

    # QA FIX 4 (spec step 6.7, SP-19): enrollment is required only through the
    # month of min(WIN_END, BENE_DEATH_DT); missing death = alive -> WIN_END.
    # (Analyst always used WIN_END, so deaths in the window became NOT_CONT_ENROLLED.)
    enr_end = F.when(F.col("DEATH").isNotNull() & (F.col("DEATH") < F.col("WIN_END")),
                     F.col("DEATH")).otherwise(F.col("WIN_END"))
    need = stays.select(*KEYS,
                        (F.year(F.date_sub("STAY_START", 90)) * 12 + F.month(F.date_sub("STAY_START", 90))).alias("M1"),
                        (F.year(enr_end) * 12 + F.month(enr_end)).alias("M2"))
    have = (need.join(good, "BENE_ID").filter(F.col("MI").between(F.col("M1"), F.col("M2")))
                .groupBy(*KEYS).agg(F.countDistinct("MI").alias("n_good")))
    return (need.join(have, KEYS, "left")
                .withColumn("ENROLLED", F.coalesce("n_good", F.lit(0)) == F.col("M2") - F.col("M1") + 1)
                .select(*KEYS, "ENROLLED"))


def events_in_window(stays: DataFrame, ev: DataFrame, dt_col: str, flag: str) -> DataFrame:
    e = ev.select("BENE_ID", F.col(dt_col).alias("EV_DT"))
    return (stays.select(*KEYS, "STAY_END", "WIN_END").join(e, "BENE_ID")
                 .filter((F.col("EV_DT") >= F.col("STAY_END")) & (F.col("EV_DT") <= F.col("WIN_END")))
                 .select(*KEYS).dropDuplicates().withColumn(flag, F.lit(True)))


def run(spark: SparkSession, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    stays = build_stays(inputs["hha_claims"])
    stays = add_bene_info(stays, inputs["mbsf"])
    # QA FIX 2 (spec step 5, SP-18): WIN_END = STAY_END + 31; window STAY_END..WIN_END
    # inclusive = 32 calendar days (analyst had date_add(STAY_END, 30)).
    stays = stays.withColumn("WIN_END", F.date_add("STAY_END", 31))

    enr = enrollment_ok(stays, inputs["mbsf"])
    hosp = events_in_window(stays, inputs["hospice_claims"], "CLM_HOSPC_START_DT_ID", "HOSPICE")
    # LATENT L2 (spec step 8.2, SP-05/SP-06): SAS `ne '3'` keeps a blank admission
    # type; Spark `<> '3'` drops nulls. Keep nulls as unplanned.
    ip_ev = inputs["inpatient_claims"].filter(
        F.col("CLM_IP_ADMSN_TYPE_CD").isNull() | (F.col("CLM_IP_ADMSN_TYPE_CD") != "3"))
    ip = events_in_window(stays, ip_ev, "CLM_ADMSN_DT", "READMIT")
    snf = events_in_window(stays, inputs["snf_claims"], "CLM_ADMSN_DT", "SNF")

    df = (stays.join(enr, KEYS, "left").join(hosp, KEYS, "left")
               .join(ip, KEYS, "left").join(snf, KEYS, "left"))

    # LATENT L4 (SP-06): SAS character missing is blank, so a missing status is
    # not '07' etc. but IS "not in ('01','30','81')" -> NOT_COMMUNITY. Spark null
    # would fall through every branch and score DTC_SUCCESS = 1.
    s = F.coalesce(F.col("DSCHRG_STUS_CD"), F.lit(""))
    # LATENT L3 (SP-05): SAS `AGE_AT_START < 18` is TRUE when age is missing
    # (no MBSF birth date); Spark null < 18 is null and would fall through.
    df = df.withColumn(
        "EXCL_REASON",
        F.when(F.col("AGE_AT_START").isNull() | (F.col("AGE_AT_START") < 18), "UNDER_18")
         .when(s == "07", "AMA")
         .when(s == "65", "PSYCH")
         .when(s.isin("50", "51"), "HOSPICE_DISCH")
         .when(s == "06", "TRANSFER_HHA")
         .when(F.col("HOSPICE"), "HOSPICE_IN_WINDOW")
         .when(~F.col("ENROLLED"), "NOT_CONT_ENROLLED"))
    df = df.withColumn("IN_DENOM", F.col("EXCL_REASON").isNull().cast("int"))

    died = F.col("DEATH").isNotNull() & (F.col("DEATH") >= F.col("STAY_END")) & (F.col("DEATH") <= F.col("WIN_END"))
    df = df.withColumn(
        "FAIL_REASON",
        F.when(F.col("IN_DENOM") == 0, None)
         .when(~s.isin("01", "30", "81"), "NOT_COMMUNITY")
         .when(F.col("READMIT"), "UNPLANNED_ADMIT")
         .when(F.col("SNF"), "SNF_ADMIT")
         .when(died, "DEATH"))
    df = df.withColumn("DTC_SUCCESS",
                       F.when(F.col("IN_DENOM") == 1, F.col("FAIL_REASON").isNull().cast("int")))

    out = df.select(*KEYS, "STAY_END", "N_CLAIMS", "DSCHRG_STUS_CD", "AGE_AT_START",
                    "EXCL_REASON", "IN_DENOM", "DTC_SUCCESS", "FAIL_REASON").orderBy(*KEYS)

    prov = (out.groupBy("PRVDR_NUM")
               .agg(F.sum("IN_DENOM").alias("N_DENOM"), F.sum("DTC_SUCCESS").alias("N_DTC"))
               .withColumn("N_DTC", F.coalesce("N_DTC", F.lit(0)))
               # LATENT L5 (spec step 9): missing when N_DENOM = 0. Guard explicitly;
               # under ANSI mode (Spark 4 default) x/0 raises instead of returning null.
               .withColumn("OBS_DTC_RATE",
                           F.when(F.col("N_DENOM") > 0,
                                  F.round(F.col("N_DTC") / F.col("N_DENOM"), 4)))
               .orderBy("PRVDR_NUM"))
    return {"dtcpac_stays": out, "dtcpac_provider": prov}
