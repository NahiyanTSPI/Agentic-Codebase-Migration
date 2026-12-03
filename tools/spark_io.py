"""Spark session, schemas, and input/output plumbing.

Converted jobs NEVER read or write files themselves. They are pure functions:
    run(spark, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]
This module feeds them inputs and saves their outputs. That keeps the same
job.py portable between your laptop (CSV files) and Databricks (tables):
only this plumbing changes. See docs/BREAKDOWN.md, "Moving to Databricks".
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import types as T

from config import DATA_INPUT, GOLDEN, OUTPUTS

# Explicit schemas: never let Spark guess types for migration work.
# Built from the CSV headers: *_DT / *_DT_ID are dates, a few columns are
# numeric, everything else (IDs, codes with leading zeros) stays STRING.
INT_COLS = {"BENE_ENROLLMT_REF_YR", "CLM_LINE_NUM", "LINE_NUM", "REV_CNTR_UNIT_CNT"}
DOUBLE_COLS = {"CLM_PMT_AMT", "LINE_NCH_PMT_AMT"}
RAW_TABLES = ["mbsf", "providers", "hospice_claims", "hospice_revenue", "hha_claims",
              "inpatient_claims", "snf_claims", "outpatient_claims",
              "outpatient_revenue", "carrier_claims"]


def _type_for(col: str) -> T.DataType:
    if col.endswith("_DT") or col.endswith("_DT_ID") or col in ("ELECTION_START", "STAY_START", "STAY_END"):
        return T.DateType()
    if col in INT_COLS:
        return T.IntegerType()
    if col in DOUBLE_COLS:
        return T.DoubleType()
    return T.StringType()


def schema_from_header(path: Path) -> T.StructType:
    with path.open() as f:
        header = f.readline().strip().split(",")
    return T.StructType([T.StructField(c, _type_for(c)) for c in header])


def get_spark(app: str = "sas-migration") -> SparkSession:
    # Windows has no "python3"; default Spark's Python to the interpreter running this job.
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
    # Quiet Java startup logging (see tools/log4j2.properties).
    log4j = (Path(__file__).resolve().parent / "log4j2.properties").as_uri()
    spark = (
        SparkSession.builder.master(os.environ.get("SPARK_MASTER", "local[*]"))
        .appName(app)
        .config("spark.driver.extraJavaOptions", f"-Dlog4j2.configurationFile={log4j}")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
        .config("spark.ui.showConsoleProgress", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    _quiet_windows_exit()
    return spark


def _quiet_windows_exit() -> None:
    """On Windows, PySpark's exit handler runs `taskkill` on the Java process,
    which has usually stopped already, so taskkill prints 'ERROR: The process
    ... not found'. Keep the kill, hide only that command's output."""
    if os.name != "nt":
        return
    import subprocess
    from pyspark import java_gateway

    real_popen = subprocess.Popen

    def popen(cmd, *args, **kwargs):
        if isinstance(cmd, list) and "taskkill" in cmd:
            kwargs.setdefault("stdout", subprocess.DEVNULL)
            kwargs.setdefault("stderr", subprocess.DEVNULL)
        return real_popen(cmd, *args, **kwargs)

    java_gateway.Popen = popen


def read_raw(spark: SparkSession, name: str) -> DataFrame:
    """Raw source tables (in Databricks: spark.table('catalog.schema.name'))."""
    path = DATA_INPUT / f"{name}.csv"
    return spark.read.csv(str(path), header=True, schema=schema_from_header(path))


def read_upstream(spark: SparkSession, pid: str, name: str, mode: str) -> DataFrame:
    """Output of an upstream program.

    mode='golden'    -> the SAS-produced output (isolates THIS program's logic)
    mode='converted' -> the PySpark-produced output (end-to-end chain test)
    """
    base = GOLDEN if mode == "golden" else OUTPUTS
    path = base / pid / f"{name}.csv"
    return spark.read.csv(str(path), header=True, schema=schema_from_header(path))


def resolve_inputs(spark: SparkSession, declared: dict[str, str],
                   upstream_mode: str) -> dict[str, DataFrame]:
    """declared looks like {"hospice_claims": "raw:hospice_claims", "x": "<UPSTREAM_PID>:<output>"}"""
    inputs = {}
    for alias, ref in declared.items():
        source, name = ref.split(":", 1)
        if source == "raw":
            inputs[alias] = read_raw(spark, name)
        else:
            inputs[alias] = read_upstream(spark, source, name, upstream_mode)
    return inputs


def write_output(df: DataFrame, pid: str, name: str) -> Path:
    """Local demo: single CSV via pandas (fine for small data).
    In Databricks: df.write.mode('overwrite').saveAsTable(f'{catalog}.{schema}.{name}')"""
    out_dir = OUTPUTS / pid
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.csv"
    pdf = df.toPandas()
    for c in pdf.columns:  # whole numbers without ".0"
        if pdf[c].dtype.kind == "f" and pdf[c].dropna().apply(float.is_integer).all():
            pdf[c] = pdf[c].astype("Int64")
    pdf.to_csv(path, index=False)
    return path
