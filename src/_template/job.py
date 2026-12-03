"""<PID>: <one line description>

Converted from legacy/<PID>_<name>.sas
Spec: specs/<PID>/spec.md

Contract (do not change):
  INPUTS  maps an alias to "raw:<table>" or "<UPSTREAM_PID>:<output>"
  OUTPUTS lists the output names, matching specs/<PID>/parity.yaml
  run(spark, inputs) is a PURE function: no file or table I/O inside it.
"""
from __future__ import annotations

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

INPUTS = {
    "claims": "raw:claims",
}
OUTPUTS = ["example_output"]


def run(spark: SparkSession, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    claims = inputs["claims"]

    # SAS: <quote the SAS step this block replaces>
    result = claims.select("claim_id", F.col("paid_amt"))

    return {"example_output": result}
