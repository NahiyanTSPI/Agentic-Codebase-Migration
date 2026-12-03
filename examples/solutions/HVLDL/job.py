"""HVLDL REFERENCE SOLUTION (answer key; agents are blocked from reading it).

Converted from legacy/sas/01_hvldl.sas. Spec: specs/HVLDL/spec.md (demo version).
"""
from __future__ import annotations

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

INPUTS = {"hospice_claims": "raw:hospice_claims", "hospice_revenue": "raw:hospice_revenue"}
OUTPUTS = ["hvldl_stays", "hvldl_provider"]

KEYS = ["BENE_ID", "PRVDR_NUM", "ELECTION_START"]
PERIOD_START, PERIOD_END = "2024-01-01", "2025-12-31"


def run(spark: SparkSession, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    hc = inputs["hospice_claims"].withColumnRenamed("CLM_HOSPC_START_DT_ID", "ELECTION_START")
    hr = inputs["hospice_revenue"]

    # SAS: proc sort by bene prvdr start thru clm_id; if last.start  -> final claim per stay
    w = Window.partitionBy(*KEYS).orderBy(F.col("CLM_THRU_DT").desc(), F.col("CLM_ID").desc())
    stays = (hc.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1")
               .select(*KEYS, F.col("CLM_THRU_DT").alias("STAY_END"),
                       F.col("PTNT_DSCHRG_STUS_CD").alias("DSCHRG_STUS_CD"))
               .filter(F.col("STAY_END").between(F.lit(PERIOD_START).cast("date"),
                                                 F.lit(PERIOD_END).cast("date")))
               .withColumn("LOS_DAYS", F.datediff("STAY_END", "ELECTION_START") + 1))

    # Revenue lines of ALL claims in the stay, restricted to the last 3 days
    lines = (hr.drop("BENE_ID")
               .join(hc.select("CLM_ID", *KEYS), "CLM_ID")
               .join(stays.select(*KEYS, "STAY_END"), KEYS)
               .filter(F.col("REV_CNTR_DT").between(F.date_sub("STAY_END", 2), F.col("STAY_END"))))

    hlc = (lines.filter(F.col("REV_CNTR").isin("0652", "0655", "0656"))
                .select(*KEYS).distinct().withColumn("HLC", F.lit(1)))
    is_visit = (((F.substring("REV_CNTR", 1, 3) == "055") & (F.col("HCPCS_CD") == "G0299")) |
                ((F.substring("REV_CNTR", 1, 3) == "056") & (F.col("HCPCS_CD") == "G0155")))
    vdays = (lines.filter(is_visit).groupBy(*KEYS)
                  .agg(F.countDistinct("REV_CNTR_DT").alias("VDAYS")))

    s = stays.join(hlc, KEYS, "left").join(vdays, KEYS, "left")
    excl = (F.when(~F.col("DSCHRG_STUS_CD").isin("40", "41", "42"), "NOT_DIED")
             .when(F.col("LOS_DAYS") < 3, "LOS_LT_3")
             .when(F.col("HLC") == 1, "HIGH_LEVEL_CARE"))
    s = s.withColumn("EXCL_REASON", excl)
    in_denom = F.col("EXCL_REASON").isNull()
    s = (s.withColumn("IN_DENOM", F.when(in_denom, 1).otherwise(0))
          .withColumn("VISIT_DAYS_LAST3",
                      F.when(in_denom, F.coalesce("VDAYS", F.lit(0))))
          .withColumn("HVLDL_MET",
                      F.when(in_denom, F.when(F.coalesce("VDAYS", F.lit(0)) >= 2, 1).otherwise(0))))
    out = s.select(*KEYS, "STAY_END", "DSCHRG_STUS_CD", "LOS_DAYS", "EXCL_REASON",
                   "IN_DENOM", "VISIT_DAYS_LAST3", "HVLDL_MET").orderBy(*KEYS)

    prov = (out.groupBy("PRVDR_NUM")
               .agg(F.sum("IN_DENOM").alias("N_DENOM"),
                    F.coalesce(F.sum("HVLDL_MET"), F.lit(0)).alias("N_NUMER"))
               .withColumn("HVLDL_RATE",
                           F.when(F.col("N_DENOM") > 0,
                                  F.round(F.col("N_NUMER") / F.col("N_DENOM"), 4)))
               .orderBy("PRVDR_NUM"))
    return {"hvldl_stays": out, "hvldl_provider": prov}
