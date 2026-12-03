# Running the SAS programs (to create the real golden files)

The parity test compares PySpark output with SAS output. Until you run SAS,
`golden/` holds output from a pandas reference implementation
(`tools/make_golden.py`). Running the real SAS programs makes the demo
honest: **"the agent's PySpark matches what SAS actually produced."**

## 1. Copy to the SAS remote desktop
Copy the whole repo folder (or at least `data/input/` and `legacy/sas/`) to
the SAS machine. The data is 100% synthetic, but follow your normal rules for
moving files onto that machine.

## 2. Edit two paths
- `legacy/sas/00_setup_import.sas`: `%let root = C:/Users/YOURNAME/agentic-demo;`
- `legacy/sas/run_all.sas`: `%let sasdir = C:/Users/YOURNAME/agentic-demo/legacy/sas;`

Forward slashes work in Windows SAS.

## 3. Run
Open and submit `legacy/sas/run_all.sas`. It runs, in order:

| Program | What it does | Expect |
|---|---|---|
| `00_setup_import.sas` | Reads the CSVs into library RAW | Row count table (below) |
| `01_hvldl.sas` | HVLDL demo measure | PROC FREQ + 25 hospice rates |
| `02_dtc_pac.sas` | DTC-PAC demo measure | PROC FREQ + 30 agency rates |
| `99_export_golden.sas` | Exports 4 CSVs to `golden_sas/` | 4 files |

Expected row counts after import:

| table | rows |
|---|---|
| mbsf | 54,908 |
| hospice_claims | 6,990 |
| hospice_revenue | 121,511 |
| hha_claims | 10,614 |
| inpatient_claims | 7,457 |
| snf_claims | 253 |

Expected results (from the pandas reference; SAS should match):

| Output | Check |
|---|---|
| hvldl_stays | 1,474 rows; 1,085 in denominator; 735 met; NOT_DIED 228, LOS_LT_3 97, HIGH_LEVEL_CARE 64 |
| hvldl_provider | 25 hospices; overall 735 / 1,085 = 0.6774; range 0.2500 to 0.9787 |
| dtcpac_stays | 1,518 rows; 1,181 in denominator; 887 successes |
| dtcpac_provider | 30 agencies; overall 887 / 1,181 = 0.7511; range 0.6042 to 0.8750 |

Take a screenshot of the SAS log and of the PROC PRINT rates. They make good
"before" slides.

## 4. Bring the results back and compare
Copy `golden_sas/` from the SAS machine into the repo root on your laptop
(next to `golden/`), then:

```bash
python tools/compare_golden.py            # SAS vs pandas reference
python tools/compare_golden.py --promote  # if PASS: SAS files become golden/
```

- **PASS:** SAS and pandas, written independently, agree. From now on the
  parity test uses real SAS output.
- **FAIL:** the report shows which columns differ. Run
  `python tools/compare_golden.py --show-examples` (fine here, the data is
  synthetic) and check the SAS log. Most likely causes: a path typo, a
  character length truncating a value, or a date read as text.

## Troubleshooting
- `ERROR: Create of library RAW failed` (then `Libref RAW is not assigned`
  everywhere): `options dlcreatedir` creates only ONE folder level, and
  `sas_lib/` does not exist yet. Create `sas_lib\raw` and `sas_lib\out` in the
  repo folder once (`mkdir sas_lib\raw, sas_lib\out` in PowerShell), then
  re-run.
- `ERROR: Physical file does not exist`: check `&root`; the CSVs must be in
  `&root/data/input/`.
- Dates show as numbers in the CSV: a FORMAT statement is missing; the
  programs set `yymmdd10.` on every date they output.
- Missing numbers exported as `.`: harmless, the parity test treats `.` as blank.
- Leading zeros lost (`1` instead of `01`): a code was read as numeric. All
  codes are read with `$` informats in `00_setup_import.sas`.
