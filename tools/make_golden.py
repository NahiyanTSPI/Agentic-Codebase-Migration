"""Reference implementation of the two demo measures in plain pandas.

ROLE: a stand-in for SAS so the repo works end to end before you run SAS.
Once you have run legacy/sas/*.sas on the SAS server, copy the SAS outputs into
golden/ (see docs/RUN_SAS.md). tools/compare_golden.py then checks that the SAS
golden files and this reference agree, which validates both.

Written straight from specs/HVLDL/spec.md and specs/DTCPAC/spec.md, independently
of the PySpark solutions, so parity between them is a real cross-check.

Usage:  python tools/make_golden.py            -> golden/<PID>/*.csv
        python tools/make_golden.py --out DIR  -> DIR/<PID>/*.csv
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from config import DATA_INPUT, GOLDEN

D = timedelta


def read(name: str) -> pd.DataFrame:
    return pd.read_csv(DATA_INPUT / f"{name}.csv", dtype=str, keep_default_na=False)


def to_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.replace("", None)).dt.date


def sas_round(x: float, places: int = 4):
    """SAS ROUND: half away from zero."""
    if x is None or pd.isna(x):
        return None
    q = 10 ** places
    return float(np.sign(x) * np.floor(abs(x) * q + 0.5) / q)


# ============================================================== HVLDL
def hvldl() -> dict[str, pd.DataFrame]:
    hc = read("hospice_claims")
    hr = read("hospice_revenue")
    for c in ("CLM_FROM_DT", "CLM_THRU_DT", "CLM_HOSPC_START_DT_ID"):
        hc[c] = to_date(hc[c])
    hr["REV_CNTR_DT"] = to_date(hr["REV_CNTR_DT"])

    keys = ["BENE_ID", "PRVDR_NUM", "CLM_HOSPC_START_DT_ID"]
    # Steps 1-2: stays and final claim (latest thru date, ties by highest CLM_ID)
    hc = hc.sort_values(keys + ["CLM_THRU_DT", "CLM_ID"])
    final = hc.groupby(keys, as_index=False).tail(1)
    stays = final[keys + ["CLM_THRU_DT", "PTNT_DSCHRG_STUS_CD"]].rename(columns={
        "CLM_HOSPC_START_DT_ID": "ELECTION_START", "CLM_THRU_DT": "STAY_END",
        "PTNT_DSCHRG_STUS_CD": "DSCHRG_STUS_CD"})
    # Step 3: measurement period
    stays = stays[(stays.STAY_END >= date(2024, 1, 1)) & (stays.STAY_END <= date(2025, 12, 31))].copy()
    # Step 4
    stays["LOS_DAYS"] = [(e - s).days + 1 for s, e in zip(stays.ELECTION_START, stays.STAY_END)]

    # Revenue lines with their stay key
    lines = hr.drop(columns=["BENE_ID"]).merge(hc[["CLM_ID"] + keys], on="CLM_ID").rename(
        columns={"CLM_HOSPC_START_DT_ID": "ELECTION_START"})
    lines = lines.merge(stays[["BENE_ID", "PRVDR_NUM", "ELECTION_START", "STAY_END"]],
                        on=["BENE_ID", "PRVDR_NUM", "ELECTION_START"])
    in_last3 = [(e - D(days=2)) <= d <= e if d is not None else False
                for d, e in zip(lines.REV_CNTR_DT, lines.STAY_END)]
    lines = lines[in_last3]
    k3 = ["BENE_ID", "PRVDR_NUM", "ELECTION_START"]
    hlc = lines[lines.REV_CNTR.isin(["0652", "0655", "0656"])][k3].drop_duplicates()
    hlc["HLC"] = 1
    vis = lines[((lines.REV_CNTR.str[:3] == "055") & (lines.HCPCS_CD == "G0299")) |
                ((lines.REV_CNTR.str[:3] == "056") & (lines.HCPCS_CD == "G0155"))]
    vdays = vis.groupby(k3).REV_CNTR_DT.nunique().rename("VDAYS").reset_index()

    stays = stays.merge(hlc, on=k3, how="left").merge(vdays, on=k3, how="left")

    def excl(r):
        if r.DSCHRG_STUS_CD not in ("40", "41", "42"):
            return "NOT_DIED"
        if r.LOS_DAYS < 3:
            return "LOS_LT_3"
        if r.HLC == 1:
            return "HIGH_LEVEL_CARE"
        return ""
    stays["EXCL_REASON"] = stays.apply(excl, axis=1)
    stays["IN_DENOM"] = (stays.EXCL_REASON == "").astype(int)
    stays["VISIT_DAYS_LAST3"] = np.where(stays.IN_DENOM == 1, stays.VDAYS.fillna(0), np.nan)
    stays["HVLDL_MET"] = np.where(stays.IN_DENOM == 1,
                                  (stays.VDAYS.fillna(0) >= 2).astype(int), np.nan)
    out = stays[["BENE_ID", "PRVDR_NUM", "ELECTION_START", "STAY_END", "DSCHRG_STUS_CD",
                 "LOS_DAYS", "EXCL_REASON", "IN_DENOM", "VISIT_DAYS_LAST3", "HVLDL_MET"]]
    out = out.sort_values(k3).reset_index(drop=True)

    prov = out.groupby("PRVDR_NUM").agg(N_DENOM=("IN_DENOM", "sum"),
                                        N_NUMER=("HVLDL_MET", "sum")).reset_index()
    prov["N_NUMER"] = prov.N_NUMER.astype(int)
    prov["HVLDL_RATE"] = [sas_round(n / d) if d else None for n, d in zip(prov.N_NUMER, prov.N_DENOM)]
    return {"hvldl_stays": out, "hvldl_provider": prov.sort_values("PRVDR_NUM")}


# ============================================================== DTC-PAC
def dtcpac() -> dict[str, pd.DataFrame]:
    hh = read("hha_claims")
    ip = read("inpatient_claims")
    sn = read("snf_claims")
    hs = read("hospice_claims")
    mb = read("mbsf")
    for c in ("CLM_FROM_DT", "CLM_THRU_DT"):
        hh[c] = to_date(hh[c])
    ip["CLM_ADMSN_DT"] = to_date(ip["CLM_ADMSN_DT"])
    sn["CLM_ADMSN_DT"] = to_date(sn["CLM_ADMSN_DT"])
    hs["CLM_HOSPC_START_DT_ID"] = to_date(hs["CLM_HOSPC_START_DT_ID"])

    # Step 1: stays with the 14-day rule
    hh = hh.sort_values(["BENE_ID", "PRVDR_NUM", "CLM_FROM_DT", "CLM_THRU_DT", "CLM_ID"]).reset_index(drop=True)
    stay_no, prev_key, prev_thru, n = [], None, None, 0
    for b, p, f, t in zip(hh.BENE_ID, hh.PRVDR_NUM, hh.CLM_FROM_DT, hh.CLM_THRU_DT):
        if (b, p) != prev_key or (f - prev_thru).days >= 14:
            n += 1
        stay_no.append(n)
        prev_key, prev_thru = (b, p), t
    hh["STAY_NO"] = stay_no
    # Step 2
    g = hh.groupby("STAY_NO")
    stays = pd.DataFrame({
        "BENE_ID": g.BENE_ID.first(), "PRVDR_NUM": g.PRVDR_NUM.first(),
        "STAY_START": g.CLM_FROM_DT.min(), "STAY_END": g.CLM_THRU_DT.max(),
        "N_CLAIMS": g.size()})
    fin = hh.sort_values(["STAY_NO", "CLM_THRU_DT", "CLM_ID"]).groupby("STAY_NO").tail(1)
    stays = stays.join(fin.set_index("STAY_NO").PTNT_DSCHRG_STUS_CD.rename("DSCHRG_STUS_CD")).reset_index(drop=True)
    # Step 3
    stays = stays[(stays.STAY_END >= date(2024, 1, 1)) & (stays.STAY_END <= date(2025, 11, 30))].copy()

    # Step 4: beneficiary facts across ALL MBSF years
    birth = mb.groupby("BENE_ID").BENE_BIRTH_DT.first().map(lambda s: date.fromisoformat(s))
    death = mb[mb.BENE_DEATH_DT != ""].groupby("BENE_ID").BENE_DEATH_DT.max().map(date.fromisoformat)
    stays["BIRTH"] = stays.BENE_ID.map(birth)
    stays["DEATH"] = stays.BENE_ID.map(death)

    def age(b, d):
        return d.year - b.year - (1 if (d.month, d.day) < (b.month, b.day) else 0)
    stays["AGE_AT_START"] = [age(b, s) for b, s in zip(stays.BIRTH, stays.STAY_START)]
    stays["WIN_END"] = [e + D(days=31) for e in stays.STAY_END]

    # Enrollment lookup: (bene, year, month) -> qualifies
    ok = set()
    for row in mb.itertuples(index=False):
        rd = row._asdict()
        for m in range(1, 13):
            if rd[f"MDCR_ENTLMT_BUYIN_IND_{m:02d}"] in ("3", "C") and rd[f"HMO_IND_{m:02d}"] == "0":
                ok.add((rd["BENE_ID"], int(rd["BENE_ENROLLMT_REF_YR"]), m))

    def cont_enrolled(bid, start, win_end, death_dt):
        a = start - D(days=90)
        z = min(win_end, death_dt) if isinstance(death_dt, date) else win_end
        y, m = a.year, a.month
        while (y, m) <= (z.year, z.month):
            if (bid, y, m) not in ok:
                return False
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return True

    hosp_starts = hs.groupby("BENE_ID").CLM_HOSPC_START_DT_ID.apply(lambda s: sorted(set(s))).to_dict()
    ip_unpl = ip[ip.CLM_IP_ADMSN_TYPE_CD != "3"].groupby("BENE_ID").CLM_ADMSN_DT.apply(list).to_dict()
    snf_adm = sn.groupby("BENE_ID").CLM_ADMSN_DT.apply(list).to_dict()

    def any_in(dates, a, z):
        return any(a <= d <= z for d in dates or [])

    excl, fail, succ = [], [], []
    for r in stays.itertuples(index=False):
        e = ""
        if r.AGE_AT_START < 18:
            e = "UNDER_18"
        elif r.DSCHRG_STUS_CD == "07":
            e = "AMA"
        elif r.DSCHRG_STUS_CD == "65":
            e = "PSYCH"
        elif r.DSCHRG_STUS_CD in ("50", "51"):
            e = "HOSPICE_DISCH"
        elif r.DSCHRG_STUS_CD == "06":
            e = "TRANSFER_HHA"
        elif any_in(hosp_starts.get(r.BENE_ID), r.STAY_END, r.WIN_END):
            e = "HOSPICE_IN_WINDOW"
        elif not cont_enrolled(r.BENE_ID, r.STAY_START, r.WIN_END, r.DEATH):
            e = "NOT_CONT_ENROLLED"
        excl.append(e)
        if e:
            fail.append("")
            succ.append(np.nan)
            continue
        f = ""
        if r.DSCHRG_STUS_CD not in ("01", "30", "81"):
            f = "NOT_COMMUNITY"
        elif any_in(ip_unpl.get(r.BENE_ID), r.STAY_END, r.WIN_END):
            f = "UNPLANNED_ADMIT"
        elif any_in(snf_adm.get(r.BENE_ID), r.STAY_END, r.WIN_END):
            f = "SNF_ADMIT"
        elif isinstance(r.DEATH, date) and r.STAY_END <= r.DEATH <= r.WIN_END:
            f = "DEATH"
        fail.append(f)
        succ.append(0 if f else 1)
    stays["EXCL_REASON"] = excl
    stays["IN_DENOM"] = [0 if e else 1 for e in excl]
    stays["DTC_SUCCESS"] = succ
    stays["FAIL_REASON"] = fail
    out = stays[["BENE_ID", "PRVDR_NUM", "STAY_START", "STAY_END", "N_CLAIMS", "DSCHRG_STUS_CD",
                 "AGE_AT_START", "EXCL_REASON", "IN_DENOM", "DTC_SUCCESS", "FAIL_REASON"]]
    out = out.sort_values(["BENE_ID", "PRVDR_NUM", "STAY_START"]).reset_index(drop=True)
    prov = out.groupby("PRVDR_NUM").agg(N_DENOM=("IN_DENOM", "sum"),
                                        N_DTC=("DTC_SUCCESS", "sum")).reset_index()
    prov["N_DTC"] = prov.N_DTC.astype(int)
    prov["OBS_DTC_RATE"] = [sas_round(n / d) if d else None for n, d in zip(prov.N_DTC, prov.N_DENOM)]
    return {"dtcpac_stays": out, "dtcpac_provider": prov.sort_values("PRVDR_NUM")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(GOLDEN))
    args = ap.parse_args()
    out = Path(args.out)
    for pid, fn in (("HVLDL", hvldl), ("DTCPAC", dtcpac)):
        d = out / pid
        d.mkdir(parents=True, exist_ok=True)
        for name, df in fn().items():
            df = df.copy()
            for c in df.columns:   # write whole numbers without ".0" (like SAS)
                if df[c].dtype.kind == "f" and df[c].dropna().apply(float.is_integer).all():
                    df[c] = df[c].astype("Int64")
            df.to_csv(d / f"{name}.csv", index=False)
            print(f"{pid}/{name}: {len(df):,} rows")


if __name__ == "__main__":
    main()
