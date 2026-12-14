# Implementation Plan: AR Batch Partial Paid Today Attribution

**Branch**: `002-ar-batch-partial-paid-today` | **Date**: 2026-06-26 |
**Spec**: `specs/002-ar-batch-partial-paid-today/spec.md`
**Input**: Bug report for same-account AR batch invoices with older partial
payments/deposits.

## Summary

Change Paid Today attribution so generic AR batch rows are split using
invoice-level payment fields from account history instead of lifetime paid totals
from payment detail tables. Also recognize plain `Payment` rows that PrintSmith
links to only one invoice in a multi-invoice posting sequence, but only when the
same normalized account/contact identity and invoice payment fields exactly
reconcile to the combined amount. Normalized display identity is necessary
because PrintSmith can duplicate account and contact row IDs for the same customer.
Also recognize multiple plain payment rows as one batch only when the customer
identity, exact history timestamp, linked invoices, and combined posted/payment
totals all reconcile.
Keep detail tables for balance calculation only.

For a direct payment or deposit, sum only its report-date `accounthistorydata`
amount. A same-day posting contributes no payment amount. This fixes invoice
`57392`, whose prior deposit and report-date payment were previously combined
from lifetime detail tables.

For deposits, look up one matching payment method per account-history row so
multiple `tapedepositrecord` entries cannot multiply the amount. Offset a
same-day `Deposit Returned` history row against deposits taken that day; a
return alone does not establish Paid Today activity. Invoices `57473` and
`57429` cover these cases.

## December 11, 2026 reconciliation

Compare the live report's Paid Today sum and date-scoped hidden invoices with
read-only `accounthistorydata` rows dated December 11 by `DATE(posteddate)`.
Sum nondeleted payments and deposits (types `2` and `7`), subtract deposit
returns (type `8`), and exclude `Charge` using the report's payment-method lookup.
Inspect the earlier nondeleted posting rows (type `1`) for the invoice numbers
named by the unmatched `Payment(...)` row. Compare `finalpaytotal`,
`partialpaytotal`, and posted `total` against the batch amount.

The report showed $6,024.64. PrintSmith recorded $7,038.16 in eligible receipts.
The $1,013.52 difference is one five-invoice cash batch. Four final payments
sum to $992.16, and the fifth invoice's $21.36 partial payment reconciles the
batch exactly. The original split checked one field across every invoice, so it
reported all five at zero when none of the single-field sums matched.

Preserve the existing order of single-field checks. For a generic batch with no
exact single-field match, use the listed invoices' preceding posting rows to
test final and partial payment amounts in integer cents. Count a mixed result
only when a single invoice-level allocation matches the dated payment. The
search stops above 10,000 distinct subtotals to bound report generation time.
Log the date, history row ID, and amount for any unresolved generic batch.
Exercise both paths offline and add the five-invoice case to the mandatory live
payment suite. Compare existing release snapshot dates with the prior version
using the same local settings and read-only database access.

The new regression failed against the original code and passed with the fix.
The updated report returned $7,038.16 against live PrintSmith, all nine live
payment regressions passed, and the 12 existing snapshot dates matched the
prior code. The Windows release still requires its approved server baseline.

## Technical Context

**Language/Version**: Python 3.x  
**Primary Dependencies**: FastAPI, psycopg2  
**Storage**: PostgreSQL PrintSmith database  
**Testing**: unittest/pytest-compatible live regression tests  
**Target Platform**: Local/server-hosted reporting web app  
**Project Type**: Python web service  
**Performance Goals**: Avoid expensive per-row scans beyond the listed invoices
in each AR batch  
**Constraints**: Preserve `PROTECTED_RULES.md`, invoice-only filtering, and
existing batch attribution
**Scale/Scope**: Paid Today section only; generic `Payment(...)` batches and
exactly reconciled single- or multi-row plain `Payment` posting batches

## Constitution Check

- [x] Production accounting accuracy preserved
- [x] Invoice-only reporting preserved where applicable
- [x] Behavior traces to spec requirements
- [x] Local runtime state kept out of source-controlled behavior unless specified
- [x] SQL & Report Logic role reviewed

## Project Structure

```text
app/services/report_service.py
tests/test_batch_payment.py
specs/002-ar-batch-partial-paid-today/
```

**Structure Decision**: Keep change scoped to report service and existing live
regression test file.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Live DB regression | Existing app tests use live PrintSmith data | Mocking would miss the PrintSmith account-history shape that caused the bug |
