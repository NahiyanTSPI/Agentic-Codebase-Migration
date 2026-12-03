/*********************************************************************
 Program : 99_export_golden.sas
 Purpose : Export the SAS results as CSV "golden" files. These are the
           source of truth for the parity test.
 Run     : AFTER 00, 01 and 02 in the same SAS session.
 Output  : &root/golden_sas/HVLDL/*.csv and &root/golden_sas/DTCPAC/*.csv
           Copy the golden_sas folder back to your laptop, then run
           python tools/compare_golden.py   (see docs/RUN_SAS.md)
*********************************************************************/

options missing=' ' dlcreatedir;   /* missing numbers export as blanks */

/* create the output folders */
libname _g1 "&root/golden_sas";        libname _g1 clear;
libname _g2 "&root/golden_sas/HVLDL";  libname _g2 clear;
libname _g3 "&root/golden_sas/DTCPAC"; libname _g3 clear;

%macro export(ds=, pid=);
  proc export data=out.&ds
      outfile="&root/golden_sas/&pid/&ds..csv"
      dbms=csv replace;
  run;
%mend export;

%export(ds=hvldl_stays,     pid=HVLDL);
%export(ds=hvldl_provider,  pid=HVLDL);
%export(ds=dtcpac_stays,    pid=DTCPAC);
%export(ds=dtcpac_provider, pid=DTCPAC);

options missing='.';
