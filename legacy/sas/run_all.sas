/*********************************************************************
 Program : run_all.sas
 Purpose : Run everything in order. Edit &root in 00_setup_import.sas
           first, and set the same path below.
*********************************************************************/
%let sasdir = C:/Users/YOURNAME/agentic-demo/legacy/sas;   /* <-- EDIT THIS */

%include "&sasdir/00_setup_import.sas";
%include "&sasdir/01_hvldl.sas";
%include "&sasdir/02_dtc_pac.sas";
%include "&sasdir/99_export_golden.sas";
