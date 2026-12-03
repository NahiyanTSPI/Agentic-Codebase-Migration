"""DTCPAC REFERENCE SOLUTION (answer key; agents are blocked from reading it).

Converted from legacy/sas/02_dtc_pac.sas. Spec: specs/DTCPAC/spec.md (demo version).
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
PERIOD_START, PERIOD_END = "2024-01-01", "2025-11-30"
GAP_DAYS = 14
KEYS = ["BENE_ID", "PRVDR_NUM", "STAY_START"]


def run(spark: SparkSession, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    hh = inputs["hha_claims"]
    mb = inputs["mbsf"]

    # SAS: by bene prvdr; days_between = from - lag(thru); new stay if first. or >= 14
    w = Window.partitionBy("BENE_ID", "PRVDR_NUM").orderBy("CLM_FROM_DT", "CLM_THRU_DT", "CLM_ID")
    hh = (hh.withColumn("_prev_thru", F.lag("CLM_THRU_DT").over(w))
            .withColumn("_new", F.when(F.col("_prev_thru").isNull() |
                                       (F.datediff("CLM_FROM_DT", "_prev_thru") >= GAP_DAYS), 1).otherwise(0))
            .withColumn("STAY_NO", F.sum("_new").over(w.rowsBetween(Window.unboundedPreceding, 0))))
    sk = ["BENE_ID", "PRVDR_NUM", "STAY_NO"]
    wl = Window.partitionBy(*sk).orderBy(F.col("CLM_THRU_DT").desc(), F.col("CLM_ID").desc())
    final_status = (hh.withColumn("_rn", F.row_number().over(wl)).filter("_rn = 1")
                      .select(*sk, F.col("PTNT_DSCHRG_STUS_CD").alias("DSCHRG_STUS_CD")))
    stays = (hh.groupBy(*sk).agg(F.min("CLM_FROM_DT").alias("STAY_START"),
                                 F.max("CLM_THRU_DT").alias("STAY_END"),
                                 F.count(F.lit(1)).alias("N_CLAIMS"))
               .join(final_status, sk)
               .filter(F.col("STAY_END").between(F.lit(PERIOD_START).cast("date"),
                                                 F.lit(PERIOD_END).cast("date")))
               .withColumn("WIN_END", F.date_add("STAY_END", 31)))

    # Beneficiary facts across ALL years (death only on the death-year row)
    bene = mb.groupBy("BENE_ID").agg(F.min("BENE_BIRTH_DT").alias("BIRTH"),
                                     F.max("BENE_DEATH_DT").alias("DEATH"))
    md = lambda c: F.month(c) * 100 + F.dayofmonth(c)  # noqa: E731
    stays = (stays.join(bene, "BENE_ID", "left")
                  .withColumn("AGE_AT_START", F.year("STAY_START") - F.year("BIRTH") -
                              F.when(md("STAY_START") < md("BIRTH"), 1).otherwise(0)))

    # Enrollment: one row per bene-month that qualifies (A and B, not MA)
    months = []
    for m in range(1, 13):
        months.append(mb.select("BENE_ID", "BENE_ENROLLMT_REF_YR", F.lit(m).alias("M"),
                                F.col(f"MDCR_ENTLMT_BUYIN_IND_{m:02d}").alias("BUYIN"),
                                F.col(f"HMO_IND_{m:02d}").alias("HMO")))
    enr = months[0]
    for x in months[1:]:
        enr = enr.unionByName(x)
    ok_months = (enr.filter(F.col("BUYIN").isin("3", "C") & (F.col("HMO") == "0"))
                    .select("BENE_ID", (F.col("BENE_ENROLLMT_REF_YR") * 12 + F.col("M") - 1).alias("MIDX")))
    midx = lambda c: F.year(c) * 12 + F.month(c) - 1  # noqa: E731
    enr_end = F.when(F.col("DEATH").isNotNull() & (F.col("DEATH") < F.col("WIN_END")),
                     F.col("DEATH")).otherwise(F.col("WIN_END"))
    req = (stays.select(*KEYS, midx(F.date_sub("STAY_START", 90)).alias("M_FROM"),
                        midx(enr_end).alias("M_TO")))
    have = (req.join(ok_months, "BENE_ID")
               .filter(F.col("MIDX").between(F.col("M_FROM"), F.col("M_TO")))
               .groupBy(*KEYS).agg(F.countDistinct("MIDX").alias("N_OK")))
    enrolled = (req.join(have, KEYS, "left")
                   .withColumn("CONT_ENR", F.coalesce("N_OK", F.lit(0)) == (F.col("M_TO") - F.col("M_FROM") + 1))
                   .select(*KEYS, "CONT_ENR"))

    def flag_events(df_events: DataFrame, date_col: str, name: str) -> DataFrame:
        return (stays.select(*KEYS, "STAY_END", "WIN_END")
                     .join(df_events.select("BENE_ID", F.col(date_col).alias("_d")), "BENE_ID")
                     .filter(F.col("_d").between(F.col("STAY_END"), F.col("WIN_END")))
                     .select(*KEYS).distinct().withColumn(name, F.lit(1)))

    hosp = flag_events(inputs["hospice_claims"], "CLM_HOSPC_START_DT_ID", "HOSP_WIN")
    unpl = flag_events(inputs["inpatient_claims"].filter(F.col("CLM_IP_ADMSN_TYPE_CD") != "3"),
                       "CLM_ADMSN_DT", "UNPL")
    snf = flag_events(inputs["snf_claims"], "CLM_ADMSN_DT", "SNF")

    s = (stays.join(enrolled, KEYS, "left").join(hosp, KEYS, "left")
              .join(unpl, KEYS, "left").join(snf, KEYS, "left"))
    st = F.col("DSCHRG_STUS_CD")
    excl = (F.when(F.col("AGE_AT_START") < 18, "UNDER_18")
             .when(st == "07", "AMA")
             .when(st == "65", "PSYCH")
             .when(st.isin("50", "51"), "HOSPICE_DISCH")
             .when(st == "06", "TRANSFER_HHA")
             .when(F.col("HOSP_WIN") == 1, "HOSPICE_IN_WINDOW")
             .when(~F.col("CONT_ENR"), "NOT_CONT_ENROLLED"))
    died_in_win = (F.col("DEATH").isNotNull() &
                   F.col("DEATH").between(F.col("STAY_END"), F.col("WIN_END")))
    fail = (F.when(~st.isin("01", "30", "81"), "NOT_COMMUNITY")
             .when(F.col("UNPL") == 1, "UNPLANNED_ADMIT")
             .when(F.col("SNF") == 1, "SNF_ADMIT")
             .when(died_in_win, "DEATH"))
    s = s.withColumn("EXCL_REASON", excl)
    in_denom = F.col("EXCL_REASON").isNull()
    s = (s.withColumn("IN_DENOM", F.when(in_denom, 1).otherwise(0))
          .withColumn("FAIL_REASON", F.when(in_denom, fail))
          .withColumn("DTC_SUCCESS", F.when(in_denom, F.when(F.col("FAIL_REASON").isNull(), 1).otherwise(0))))
    out = s.select(*KEYS, "STAY_END", "N_CLAIMS", "DSCHRG_STUS_CD", "AGE_AT_START",
                   "EXCL_REASON", "IN_DENOM", "DTC_SUCCESS", "FAIL_REASON").orderBy(*KEYS)
    prov = (out.groupBy("PRVDR_NUM")
               .agg(F.sum("IN_DENOM").alias("N_DENOM"),
                    F.coalesce(F.sum("DTC_SUCCESS"), F.lit(0)).alias("N_DTC"))
               .withColumn("OBS_DTC_RATE", F.when(F.col("N_DENOM") > 0,
                                                  F.round(F.col("N_DTC") / F.col("N_DENOM"), 4)))
               .orderBy("PRVDR_NUM"))
    return {"dtcpac_stays": out, "dtcpac_provider": prov}
