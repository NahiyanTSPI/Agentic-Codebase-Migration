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
    hh = hh.withColumn("new_stay", F.when(F.col("prev_thru").isNull() | (F.col("gap") > 2), 1).otherwise(0))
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
    # birth and death date from the MBSF for the year of discharge
    bene_year = mb.select("BENE_ID", "BENE_ENROLLMT_REF_YR",
                          F.col("BENE_BIRTH_DT").alias("BIRTH"),
                          F.col("BENE_DEATH_DT").alias("DEATH"))
    stays = stays.withColumn("DISCH_YR", F.year("STAY_END"))
    stays = stays.join(bene_year, (stays.BENE_ID == bene_year.BENE_ID) &
                       (stays.DISCH_YR == bene_year.BENE_ENROLLMT_REF_YR), "left") \
                 .drop(bene_year.BENE_ID).drop("BENE_ENROLLMT_REF_YR")
    age = F.floor(F.months_between("STAY_START", "BIRTH") / 12)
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

    need = stays.select(*KEYS,
                        (F.year(F.date_sub("STAY_START", 90)) * 12 + F.month(F.date_sub("STAY_START", 90))).alias("M1"),
                        (F.year("WIN_END") * 12 + F.month("WIN_END")).alias("M2"))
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
    # 31-day follow-up window after discharge
    stays = stays.withColumn("WIN_END", F.date_add("STAY_END", 30))

    enr = enrollment_ok(stays, inputs["mbsf"])
    hosp = events_in_window(stays, inputs["hospice_claims"], "CLM_HOSPC_START_DT_ID", "HOSPICE")
    ip = events_in_window(stays, inputs["inpatient_claims"].filter("CLM_IP_ADMSN_TYPE_CD <> '3'"),
                          "CLM_ADMSN_DT", "READMIT")
    snf = events_in_window(stays, inputs["snf_claims"], "CLM_ADMSN_DT", "SNF")

    df = (stays.join(enr, KEYS, "left").join(hosp, KEYS, "left")
               .join(ip, KEYS, "left").join(snf, KEYS, "left"))

    s = F.col("DSCHRG_STUS_CD")
    df = df.withColumn(
        "EXCL_REASON",
        F.when(F.col("AGE_AT_START") < 18, "UNDER_18")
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
               .withColumn("OBS_DTC_RATE", F.round(F.col("N_DTC") / F.col("N_DENOM"), 4))
               .orderBy("PRVDR_NUM"))
    return {"dtcpac_stays": out, "dtcpac_provider": prov}
