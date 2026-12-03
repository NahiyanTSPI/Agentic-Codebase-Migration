# Spec: <PID> <program name>

Source: `legacy/<file>.sas`
Status: draft

## Purpose
<fill: one or two sentences on what the program does and who uses the output>

## Inputs
| alias | source | grain (one row per) | columns used |
|---|---|---|---|
| <fill> | raw:<table> or <PID>:<output> | <fill> | <fill> |

## Outputs
| name | grain (one row per) | keys | columns |
|---|---|---|---|
| <fill> | <fill> | <fill> | <fill> |

## Business Logic
Numbered steps, in the order SAS executes them. Quote the SAS statement for each step.
1. <fill>

## SAS Semantics To Preserve
List every SAS behavior the PySpark code must reproduce exactly
(missing values, FIRST./LAST., RETAIN, SUM() vs +, sort order, blank character
missing, date functions, macro variables). Reference the pattern ID from
`.claude/skills/sas-to-pyspark/references/patterns.md` where one applies.
- <fill>

## Edge Cases
- <fill>

## Acceptance Criteria
At least 3, in Given / When / Then form. The parity test is always the first one.
- Given the same input as SAS, When the PySpark job runs, Then parity.py reports PASS for every output
- Given <fill>, When <fill>, Then <fill>
- Given <fill>, When <fill>, Then <fill>

## Open Questions
- <fill, or write "None">

Approved-by:
