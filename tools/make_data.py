"""Generate SYNTHETIC Medicare Part A and Part B data in a CMS RIF/CCW-like layout.

Fully synthetic: no real beneficiaries, providers, or claims. Column names follow
the CCW Research Identifiable File conventions so the code looks like real work,
but values are generated here with a fixed seed.

Files written to data/input/ (treat as "PHI" in the demo: agents may not read):
    mbsf.csv               one row per beneficiary per year (2023-2025), monthly enrollment
    providers.csv          hospices, home health agencies, hospitals, LTCHs, SNFs
    hospice_claims.csv     Part A hospice claim headers (monthly claims per election)
    hospice_revenue.csv    hospice revenue center lines (level of care + visits)
    hha_claims.csv         Part A home health claim headers (30-day periods)
    inpatient_claims.csv   Part A inpatient stays (short-term and LTCH)
    snf_claims.csv         Part A SNF stays
    outpatient_claims.csv  Part B outpatient claim headers
    outpatient_revenue.csv Part B outpatient revenue lines (ED, observation, clinic)
    carrier_claims.csv     Part B carrier (physician) claim lines
And data/sample/ with ~20 rows per file that agents ARE allowed to read.

Edge cases are planted on purpose for both demo measures (see docs/DATA.md).

Usage: python tools/make_data.py [--benes 20000]
"""
from __future__ import annotations

import argparse
import csv
import random
from collections import Counter
from datetime import date, timedelta

from config import DATA_INPUT, DATA_SAMPLE

SEED = 20261203
START, END = date(2023, 1, 1), date(2025, 12, 31)
YEARS = [2023, 2024, 2025]
D = timedelta


def iso(d):
    return d.isoformat() if d else ""


def month_end(d: date) -> date:
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - D(days=1)


class Gen:
    def __init__(self, n_benes: int, seed: int = SEED):
        self.r = random.Random(seed)
        self.n_benes = n_benes
        self.rows = {k: [] for k in [
            "mbsf", "providers", "hospice_claims", "hospice_revenue", "hha_claims",
            "inpatient_claims", "snf_claims", "outpatient_claims",
            "outpatient_revenue", "carrier_claims"]}
        self.seq = Counter()
        self.census = Counter()   # edge-case counts, printed at the end
        self._providers()

    # ------------------------------------------------------------ helpers
    def cid(self, prefix: str) -> str:
        self.seq[prefix] += 1
        return f"{prefix}{self.seq[prefix]:08d}"

    def rdate(self, a: date, b: date) -> date:
        return a + D(days=self.r.randint(0, (b - a).days))

    # ------------------------------------------------------------ providers
    def _providers(self):
        r = self.r
        states = ["45", "04", "37", "19", "32"]   # SSA-style state codes
        self.hospices, self.hhas, self.ipps, self.ltchs, self.snfs = [], [], [], [], []
        specs = [("HOSPICE", 25, 1501, self.hospices), ("HHA", 30, 7001, self.hhas),
                 ("IPPS", 40, 1, self.ipps), ("LTCH", 5, 2001, self.ltchs),
                 ("SNF", 30, 5001, self.snfs)]
        for ptype, n, base, bucket in specs:
            for i in range(n):
                st = states[i % len(states)]
                num = f"{st}{base + i:04d}"
                bucket.append(num)
                self.rows["providers"].append({
                    "PRVDR_NUM": num, "PRVDR_TYPE": ptype,
                    "PRVDR_NAME": f"Synthetic {ptype.title()} {i + 1:02d}",
                    "STATE_CODE": st})
        # Hospice quality profile: probability of an RN/MSW visit on each of the last 3 days
        self.hospice_q = {h: r.uniform(0.30, 0.80) for h in self.hospices}
        # Agency quality profile: shifts post-discharge event risk
        self.hha_risk = {h: r.uniform(0.6, 1.5) for h in self.hhas}

    # ------------------------------------------------------------ beneficiaries
    def run(self):
        for i in range(1, self.n_benes + 1):
            self.bene(f"BENE{i:07d}")
        self.census["benes"] = self.n_benes

    def bene(self, bid: str):
        r = self.r
        u = r.random()
        if u < 0.0015:                       # child with ESRD (under 18 edge case)
            birth = self.rdate(date(2009, 1, 1), date(2014, 12, 31))
        elif u < 0.12:                       # under 65, disability entitlement
            birth = self.rdate(date(1960, 1, 1), date(1990, 12, 31))
        elif u < 0.15:                       # ages into Medicare during 2023-2025
            birth = self.rdate(date(1958, 1, 1), date(1960, 12, 31))
        else:
            birth = self.rdate(date(1925, 1, 1), date(1957, 12, 31))
        age_2024 = 2024 - birth.year
        hazard = 0.015 if age_2024 < 65 else min(0.02 + 0.0035 * max(age_2024 - 65, 0), 0.25)
        death = None
        for yr in YEARS:
            if r.random() < hazard:
                death = self.rdate(date(yr, 1, 1), date(yr, 12, 31))
                break

        # Enrollment profile
        p = r.random()
        if p < 0.84:
            profile = ("ffs", None)
        elif p < 0.92:
            profile = ("ma_switch", self.rdate(date(2023, 3, 1), date(2025, 10, 1)))
        elif p < 0.95:
            profile = ("ma_to_ffs", self.rdate(date(2023, 3, 1), date(2025, 6, 1)))
        else:
            profile = ("a_only_gap", self.rdate(date(2023, 2, 1), date(2025, 9, 1)))
        aging_in = 0.12 <= u < 0.15
        entitle_from = (date(birth.year + 65, birth.month, 1) if aging_in else START)
        self.current = b = {"id": bid, "birth": birth, "death": death, "profile": profile,
             "entitle_from": entitle_from,
             "sex": r.choice("12"), "state": r.choice(["45", "04", "37", "19", "32"])}

        # Timeline: home health stays, possibly changing the death date
        self.home_health(b)
        self.hospice(b)
        self.background_utilization(b)
        self.clip_to_death(b)
        self.mbsf(b)

    def clip_to_death(self, b):
        """Final consistency pass: no inpatient/SNF stay may end after death."""
        if not b["death"]:
            return
        dd = iso(b["death"])
        for key in ("inpatient_claims", "snf_claims"):
            for row in reversed(self.rows[key]):
                if row["BENE_ID"] != b["id"]:
                    break
                if row["CLM_THRU_DT"] > dd:
                    row["CLM_THRU_DT"] = row["NCH_BENE_DSCHRG_DT"] = dd
                    row["PTNT_DSCHRG_STUS_CD"] = "20"

    def alive_end(self, b) -> date:
        return min(b["death"], END) if b["death"] else END

    # ------------------------------------------------------------ enrollment
    def month_status(self, b, y: int, m: int) -> tuple[str, str]:
        first = date(y, m, 1)
        if b["death"] and first > b["death"]:
            return "0", "0"
        if first < b["entitle_from"]:
            return "0", "0"
        kind, when = b["profile"]
        buyin, hmo = ("C" if b["id"][-1] in "05" else "3"), "0"
        if kind == "ma_switch" and first >= when.replace(day=1):
            hmo = "C"
        elif kind == "ma_to_ffs" and first < when.replace(day=1):
            hmo = "C"
        elif kind == "a_only_gap" and when.replace(day=1) <= first < (when + D(days=120)).replace(day=1):
            buyin = "1"
        return buyin, hmo

    def mbsf(self, b):
        for y in YEARS:
            if b["death"] and b["death"] < date(y, 1, 1):
                continue
            months = [self.month_status(b, y, m) for m in range(1, 13)]
            if all(bi == "0" for bi, _ in months):
                continue
            row = {"BENE_ENROLLMT_REF_YR": y, "BENE_ID": b["id"],
                   "BENE_BIRTH_DT": iso(b["birth"]),
                   # Death date appears ONLY on the death-year row (realistic trap)
                   "BENE_DEATH_DT": iso(b["death"]) if b["death"] and b["death"].year == y else "",
                   "BENE_SEX_IDENT_CD": b["sex"], "STATE_CODE": b["state"]}
            for m, (bi, h) in enumerate(months, 1):
                row[f"MDCR_ENTLMT_BUYIN_IND_{m:02d}"] = bi
            for m, (bi, h) in enumerate(months, 1):
                row[f"HMO_IND_{m:02d}"] = h
            self.rows["mbsf"].append(row)

    # ------------------------------------------------------------ inpatient / SNF
    def inpatient(self, b, admit: date, adm_type: str, ltch: bool = False):
        los = self.r.randint(2, 9) if not ltch else self.r.randint(10, 30)
        disch = admit + D(days=los)
        if b["death"] and disch > b["death"]:
            disch = b["death"]
        self.rows["inpatient_claims"].append({
            "CLM_ID": self.cid("IP"), "BENE_ID": b["id"],
            "PRVDR_NUM": self.r.choice(self.ltchs if ltch else self.ipps),
            "CLM_FROM_DT": iso(admit), "CLM_THRU_DT": iso(disch),
            "CLM_ADMSN_DT": iso(admit), "NCH_BENE_DSCHRG_DT": iso(disch),
            "CLM_IP_ADMSN_TYPE_CD": adm_type,
            "PRNCPAL_DGNS_CD": self.r.choice(["I509", "J441", "A419", "N179", "J189", "I214", "S72001A"]),
            "CLM_DRG_CD": self.r.choice(["291", "190", "871", "682", "193", "280", "481"]),
            "PTNT_DSCHRG_STUS_CD": "20" if (b["death"] and disch == b["death"]) else self.r.choice(["01", "06", "03"]),
            "CLM_PMT_AMT": round(self.r.uniform(6000, 40000), 2)})
        return disch

    def snf(self, b, admit: date):
        disch = admit + D(days=self.r.randint(5, 40))
        if b["death"] and disch > b["death"]:
            disch = b["death"]
        self.rows["snf_claims"].append({
            "CLM_ID": self.cid("SN"), "BENE_ID": b["id"], "PRVDR_NUM": self.r.choice(self.snfs),
            "CLM_FROM_DT": iso(admit), "CLM_THRU_DT": iso(disch),
            "CLM_ADMSN_DT": iso(admit), "NCH_BENE_DSCHRG_DT": iso(disch),
            "PTNT_DSCHRG_STUS_CD": "01", "CLM_PMT_AMT": round(self.r.uniform(3000, 25000), 2)})

    # ------------------------------------------------------------ home health
    def home_health(self, b):
        r = self.r
        n = r.choices([0, 1, 2, 3], weights=[78, 15, 5, 2])[0]
        if b["birth"].year >= 2009 and r.random() < 0.6:
            n = max(n, 1)                         # make sure under-18 cases exist
        b0 = b["entitle_from"]
        cursor = self.rdate(max(START, b0), max(date(2023, 12, 31), b0 + D(days=30)))
        b["hh_ends"] = []
        for _ in range(n):
            if cursor > self.alive_end(b) - D(days=40):
                break
            start = cursor
            agency = b.pop("next_agency", None) or r.choice(self.hhas)
            # Prior hospitalization feeding the HH admission (realism)
            if r.random() < 0.55 and start - D(days=15) > max(START, b0):
                self.inpatient(b, start - D(days=r.randint(5, 14)), r.choice("12"))
            n_periods = r.choices([1, 2, 3, 4, 5], weights=[45, 30, 13, 8, 4])[0]
            claims = []
            frm = start
            for k in range(n_periods):
                thru = frm + D(days=29)
                last = k == n_periods - 1
                if last:
                    thru = frm + D(days=r.randint(5, 29))
                if thru > self.alive_end(b):
                    thru = self.alive_end(b)
                    last = True
                claims.append([frm, thru])
                if last or thru >= self.alive_end(b):
                    break
                g = r.random()
                if g < 0.82:
                    gap = 1                       # contiguous periods
                elif g < 0.97:
                    gap = r.randint(3, 13)        # same stay under 14-day rule, split under 2-day rule
                    self.census["dtc_gap_3_13"] += 1
                else:
                    gap = 13                      # boundary: still same stay
                    self.census["dtc_gap_13_exact"] += 1
                frm = thru + D(days=gap)
                if frm > self.alive_end(b):
                    break
            disch = claims[-1][1]
            died_in_stay = b["death"] is not None and disch >= b["death"]
            status = self.hh_status(died_in_stay)
            for idx, (f, t) in enumerate(claims):
                final = idx == len(claims) - 1
                self.rows["hha_claims"].append({
                    "CLM_ID": self.cid("HH"), "BENE_ID": b["id"], "PRVDR_NUM": agency,
                    "CLM_FROM_DT": iso(f), "CLM_THRU_DT": iso(t),
                    "CLM_ADMSN_DT": iso(start),
                    "PTNT_DSCHRG_STUS_CD": status if final else "30",
                    "CLM_PMT_AMT": round(r.uniform(1200, 3200), 2)})
            b["hh_ends"].append((disch, status))
            if died_in_stay:
                return
            if self.post_discharge(b, disch, status, agency):
                return
            if b["death"] and b["death"] <= disch + D(days=31):
                return
            # Next stay: sometimes exactly 14 days later at the same agency (boundary)
            if r.random() < 0.05 and status not in ("06",):
                cursor = disch + D(days=14)
                b["next_agency"] = agency
                self.census["dtc_gap_14_exact_new_stay"] += 1
            else:
                cursor = disch + D(days=r.randint(20, 300))
            if status == "06":
                cursor = disch + D(days=1)    # transfer: next stay starts right away at ANOTHER agency
                b["next_agency"] = r.choice([h for h in self.hhas if h != agency])

    def hh_status(self, died: bool) -> str:
        if died:
            return "20"
        return self.r.choices(
            ["01", "30", "81", "02", "03", "06", "07", "50", "51", "65"],
            weights=[66, 6, 2, 9, 3, 4, 1, 2, 1, 0.6])[0]

    def post_discharge(self, b, d: date, status: str, agency: str) -> bool:
        """Events in the window d .. d+31 that decide DTC success (plus boundary plants).
        Returns True when no further home health stays should be generated."""
        r = self.r
        risk = self.hha_risk[agency]
        if status in ("50", "51"):
            b["hospice_from_hh"] = d + D(days=r.randint(0, 2))      # discharged to hospice
            return True
        if status == "02":
            self.admit_if_alive(b, d + D(days=r.randint(0, 1)), "1")
            return False
        if status == "03":
            self.snf(b, d + D(days=r.randint(0, 1)))
            return False
        u = r.random()
        p_unpl = 0.085 * risk
        if u < p_unpl:
            off = r.choice(list(range(0, 31)) + [31, 31, 31, 32, 32, 32])   # plant day-31/32 boundaries
            if off == 31:
                self.census["dtc_unplanned_day31"] += 1
            if off == 32:
                self.census["dtc_unplanned_day32_outside"] += 1
            self.admit_if_alive(b, d + D(days=off), "1" if r.random() < 0.7 else "2",
                                ltch=r.random() < 0.06)
            return False
        if u < p_unpl + 0.03:
            self.admit_if_alive(b, d + D(days=r.randint(1, 31)), "3")      # elective = planned
            self.census["dtc_elective_in_window"] += 1
            return False
        if u < p_unpl + 0.05:
            adm = d + D(days=r.randint(2, 31))
            if not b["death"] or b["death"] > adm:
                self.snf(b, adm)
            return False
        if u < p_unpl + 0.075:
            new_death = d + D(days=r.randint(1, 31))                       # death in window
            if not b["death"] or b["death"] > new_death:
                b["death"] = new_death
                b["no_hospice"] = True                                     # sudden death, no hospice
                self.census["dtc_death_in_window"] += 1
                if new_death.year != d.year:
                    self.census["dtc_death_next_year_mbsf"] += 1
            return True
        if u < p_unpl + 0.095:
            b["hospice_after_hh"] = d + D(days=r.randint(3, 31))          # hospice election in window
            self.census["dtc_hospice_in_window"] += 1
            return True
        # No event. Late-December discharge: extra deaths in January (cross-year MBSF trap)
        if d.month == 12 and d.day >= 5 and d.year < 2025 and r.random() < 0.55:
            new_death = date(d.year + 1, 1, r.randint(1, 15))
            if new_death <= d + D(days=31) and (not b["death"] or b["death"] > new_death):
                b["death"] = new_death
                b["no_hospice"] = True
                self.census["dtc_death_next_year_mbsf"] += 1
                return True
        return False

    def admit_if_alive(self, b, admit: date, typ: str, ltch: bool = False):
        if b["death"] and admit > b["death"]:
            return
        if admit > END:
            return
        self.inpatient(b, admit, typ, ltch)

    # ------------------------------------------------------------ hospice
    def hospice(self, b):
        r = self.r
        stays = []
        if "hospice_from_hh" in b or "hospice_after_hh" in b:
            start = b.get("hospice_from_hh") or b.get("hospice_after_hh")
            if start <= END and (not b["death"] or start <= b["death"]):
                stays.append(("linked", start))
        if b["death"] and b["death"] < b["entitle_from"]:
            return
        if b.get("no_hospice") and not stays:
            return
        if b["death"] and b["death"] >= date(2023, 2, 1) and (stays or r.random() < 0.5):
            if not stays:
                los = r.choices([r.randint(1, 2), r.randint(3, 7), r.randint(8, 30),
                                 r.randint(31, 120), r.randint(121, 400)],
                                weights=[8, 20, 32, 28, 12])[0]
                start = max(b["death"] - D(days=los - 1), START, b["entitle_from"])
                last_hh = max([e for e, _ in b.get("hh_ends", [])], default=None)
                if last_hh and start <= last_hh:
                    start = last_hh + D(days=1)
                if start > b["death"]:
                    return
                # Some patients have an earlier election ending in a live discharge
                if r.random() < 0.08 and start - D(days=60) > START:
                    prev_start = start - D(days=r.randint(60, 120))
                    prev_end = prev_start + D(days=r.randint(10, 40))
                    if prev_end < start - D(days=5):
                        self.hospice_stay(b, prev_start, prev_end, "01", r.choice(self.hospices))
                        self.census["hvldl_two_elections"] += 1
                stays = [("death", start)]
        elif not stays and r.random() < 0.004:
            # Live discharge only (patient alive at end)
            start = self.rdate(max(date(2023, 6, 1), b["entitle_from"]), date(2025, 9, 30))
            end = start + D(days=r.randint(20, 150))
            if end < self.alive_end(b):
                self.hospice_stay(b, start, end, "01", r.choice(self.hospices))
            return
        for kind, start in stays:
            hosp = r.choice(self.hospices)
            if b["death"] and start <= b["death"]:
                self.hospice_stay(b, start, b["death"], r.choice(["40", "40", "41", "42"]), hosp)
            else:
                end = min(start + D(days=r.randint(20, 120)), END)
                self.hospice_stay(b, start, end, "01" if end < END else "30", hosp)

    def hospice_stay(self, b, start: date, end: date, final_status: str, hosp: str):
        r = self.r
        died = final_status in ("40", "41", "42")
        q = self.hospice_q[hosp]
        los = (end - start).days + 1
        if died and los < 3:
            self.census["hvldl_los_lt_3"] += 1
        # Claims are monthly
        claims = []
        f = start
        while f <= end:
            t = min(month_end(f), end)
            claims.append([self.cid("HS"), f, t])
            f = t + D(days=1)
        if died and end.day <= 2 and len(claims) > 1:
            self.census["hvldl_last3_cross_month"] += 1
        hlc_last3 = died and r.random() < 0.07
        hlc_earlier = r.random() < 0.05
        post_death_visit = died and r.random() < 0.05
        for i, (cid, f, t) in enumerate(claims):
            final = i == len(claims) - 1
            self.rows["hospice_claims"].append({
                "CLM_ID": cid, "BENE_ID": b["id"], "PRVDR_NUM": hosp,
                "CLM_FROM_DT": iso(f), "CLM_THRU_DT": iso(t),
                "CLM_HOSPC_START_DT_ID": iso(start),
                "NCH_BENE_DSCHRG_DT": iso(end) if final and final_status != "30" else "",
                "PTNT_DSCHRG_STUS_CD": final_status if final else "30",
                "CLM_PMT_AMT": round(((t - f).days + 1) * r.uniform(180, 230), 2)})
            line = 0

            def add(rev, dt, hcpcs="", units=1):
                nonlocal line
                line += 1
                self.rows["hospice_revenue"].append({
                    "CLM_ID": cid, "BENE_ID": b["id"], "CLM_LINE_NUM": line,
                    "REV_CNTR": rev, "REV_CNTR_DT": iso(dt), "HCPCS_CD": hcpcs,
                    "REV_CNTR_UNIT_CNT": units})

            add("0651", f, "", (t - f).days + 1)           # routine home care days
            day = f
            while day <= t:
                last3 = died and (end - day).days <= 2
                p_rn = q if last3 else 0.28
                p_msw = q * 0.35 if last3 else 0.05
                if r.random() < p_rn:
                    add("0551", day, "G0299", r.randint(2, 6))       # RN visit
                    if last3 and r.random() < 0.25:
                        add("0551", day, "G0299", r.randint(1, 3))   # second RN visit same day
                        self.census["hvldl_two_visits_same_day"] += 1
                if r.random() < p_msw:
                    add("0561", day, "G0155", r.randint(2, 4))       # MSW visit
                if r.random() < (0.30 if last3 else 0.12):
                    add("0551", day, "G0300", r.randint(2, 5))       # LPN visit (does NOT count)
                if r.random() < 0.30:
                    add("0571", day, "G0156", r.randint(2, 6))       # aide visit (does NOT count)
                day += D(days=1)
            if final and hlc_last3:
                code = r.choice(["0656", "0652", "0655"])
                add(code, end - D(days=r.randint(0, 2)), "", 1)
                self.census[f"hvldl_hlc_last3_{code}"] += 1
            if i == 0 and hlc_earlier and los > 10:
                add("0656", f + D(days=1), "", 2)                    # GIP early: does NOT exclude
                self.census["hvldl_gip_early_not_excluded"] += 1
            if final and post_death_visit:
                add("0551", end + D(days=1), "G0299", 2)            # dated after death: never counts
                self.census["hvldl_visit_after_death"] += 1

    # ------------------------------------------------------------ Part B and other utilization
    def background_utilization(self, b):
        r = self.r
        alive_to = self.alive_end(b)
        b0 = max(START, b["entitle_from"])
        if b0 > alive_to:
            return
        # Background inpatient stays
        for _ in range(r.choices([0, 1, 2], weights=[85, 12, 3])[0]):
            adm = self.rdate(b0, alive_to)
            self.admit_if_alive(b, adm, r.choice("1123"))
        # Outpatient (Part B institutional)
        for _ in range(r.choices([0, 1, 2, 3, 4], weights=[45, 25, 15, 10, 5])[0]):
            dt = self.rdate(b0, alive_to)
            cid = self.cid("OP")
            kind = r.choices(["ED", "OBS", "CLINIC"], weights=[35, 10, 55])[0]
            self.rows["outpatient_claims"].append({
                "CLM_ID": cid, "BENE_ID": b["id"], "PRVDR_NUM": r.choice(self.ipps),
                "CLM_FROM_DT": iso(dt), "CLM_THRU_DT": iso(dt + D(days=1 if kind == "OBS" else 0)),
                "PRNCPAL_DGNS_CD": r.choice(["R079", "R0602", "N390", "M545", "I10", "E119"]),
                "CLM_PMT_AMT": round(r.uniform(150, 3500), 2)})
            revs = {"ED": [("0450", "99284"), ("0300", "80053")],
                    "OBS": [("0762", "G0378"), ("0450", "99285")],
                    "CLINIC": [("0510", "G0463")]}[kind]
            for n, (rev, hcpcs) in enumerate(revs, 1):
                self.rows["outpatient_revenue"].append({
                    "CLM_ID": cid, "BENE_ID": b["id"], "CLM_LINE_NUM": n, "REV_CNTR": rev,
                    "REV_CNTR_DT": iso(dt), "HCPCS_CD": hcpcs,
                    "REV_CNTR_UNIT_CNT": 1 if rev != "0762" else r.randint(8, 30)})
        # Carrier (Part B professional)
        for _ in range(r.choices([0, 2, 4, 6, 9], weights=[15, 25, 30, 20, 10])[0]):
            dt = self.rdate(b0, alive_to)
            cid = self.cid("CR")
            for n in range(1, r.choice([1, 1, 2]) + 1):
                self.rows["carrier_claims"].append({
                    "CLM_ID": cid, "BENE_ID": b["id"], "LINE_NUM": n,
                    "CLM_FROM_DT": iso(dt), "CLM_THRU_DT": iso(dt),
                    "LINE_HCPCS_CD": r.choice(["99213", "99214", "99232", "93000", "36415", "G0439"]),
                    "PRF_PHYSN_NPI": f"9{r.randint(100000000, 999999999)}",
                    "LINE_ICD_DGNS_CD": r.choice(["I10", "E119", "J449", "I509", "M170", "Z0000"]),
                    "LINE_NCH_PMT_AMT": round(r.uniform(15, 220), 2)})


def write(rows: dict, out_dir, sample: bool = False):
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = None
    if sample:
        keep = {r["BENE_ID"] for r in rows["hospice_claims"][:8]} | \
               {r["BENE_ID"] for r in rows["hha_claims"][:8]}
    for name, data in rows.items():
        if not data:
            continue
        if sample and name != "providers":
            data = [r for r in data if r.get("BENE_ID") in keep][:25] or data[:10]
        with (out_dir / f"{name}.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
            w.writeheader()
            w.writerows(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--benes", type=int, default=20000)
    args = ap.parse_args()
    g = Gen(args.benes)
    g.run()
    # stable order (by beneficiary, then claim) like an extract
    for k, v in g.rows.items():
        if k != "providers":
            v.sort(key=lambda r: (r["BENE_ID"], r.get("CLM_ID", ""), r.get("BENE_ENROLLMT_REF_YR", 0)))
    write(g.rows, DATA_INPUT)
    write(g.rows, DATA_SAMPLE, sample=True)
    print("rows written to data/input/:")
    for k, v in g.rows.items():
        print(f"  {k:20s} {len(v):>9,}")
    print("planted edge cases:")
    for k, v in sorted(g.census.items()):
        print(f"  {k:32s} {v:>6,}")


if __name__ == "__main__":
    main()
