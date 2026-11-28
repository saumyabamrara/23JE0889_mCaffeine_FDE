# PEP Brands Purchase Order Desk

**Saumya Bamrara · 23JE0889**  
[Live app sign-in](https://mcaffeine-po.onrender.com/login) · [Database health](https://mcaffeine-po.onrender.com/health)

## Demo accounts

All four demo users use the same password: **Mcaff-Demo-2026!**. Use sample POs in this public demo.

| Username | Role |
| --- | --- |
| creator1 | Creator |
| creator2 | Creator |
| approver1 | Approver |
| lead1 | Creator and Approver |

Sign in as a Creator, upload a PDF, review or enter the fields, then submit. Sign in as an Approver, open the queue, and reject with a reason. The Creator can edit and resubmit the same PO. The Approver can then approve it. Refresh the owner's PO detail to see the four audit entries and the final lock.

## Run locally

Use Python 3.13 or newer. Install with *python -m pip install -r requirements.txt*. Set the three variables listed in *.env.example* in your shell. Use a TLS-capable Postgres URL, the Supabase project URL, and a server-side Supabase Storage key. Create a private bucket called *purchase-orders*. Run *python -m uvicorn main:app* and open */login*. Startup applies the idempotent SQL schema and seeds the four demo users. Keep your actual service credentials in shell or hosting settings.

## Request path

~~~mermaid
flowchart LR
    B["Browser"] -->|PDF and session| A["FastAPI"]
    A -->|Original bytes| S["Private object storage"]
    A -->|PO data and history| D["Supabase Postgres"]
    A -->|Redirect to review form| B
~~~

The backend authenticates the upload and checks its size and PDF header, extracts when possible, writes the PDF under a generated key, and saves an editable draft in Postgres. A duplicate PO number returns 409 and triggers cleanup of the unlinked object. Reopening a PDF uses the same access check as the detail page and then returns a short-lived signed URL.

## Access and validation

*workflow.py* resolves the session and role on the server. Missing or expired sessions return 401. Forbidden actions, including self-approval and self-rejection, return 403. Cross-owner reads outside the review queue return 404 to avoid revealing a PO's existence. State conflicts return 409. Status mutations hold a Postgres row lock and write the action history in the same transaction. *schema.sql* enforces one normalized number across all creators and statuses.

On submission, required fields are checked again. The server uses exact decimals and a ₹1 tolerance for each line and for the PO total. The review page calls out unchecked totals when there are no lines.

## PDF reading and limits

L1 extracts the PO number, date, vendor, and printed total. L2 extracts line items in the supplied digital layouts, including wrapped descriptions. *pdf_extract.py* uses pdfplumber's text layer. It expects recognizable labels and parseable header values before filling a draft. The garbled sample opens a manual form with its PDF retained. Sample 2's printed ₹1,42,500 conflicts with the calculated ₹1,24,500 and blocks submission. The resent sample repeats the PO number and is rejected when the original already exists.

Scanned, garbled and unsupported templates can be entered manually. OCR is deferred. A future OCR step would rasterize pages, read text with coordinates, feed the results into the same parser and require human review for uncertain fields. The parser targets the provided layouts, with a 30-page limit and up to 100 line items.

The live demo already contains the clean QA sample under **lead1 → My purchase orders → PO-2026-001**. Open that record to inspect its five extracted rows. Uploading the unmodified clean or resent PDF again exercises duplicate detection. To try a fresh clean upload on this shared demo, change the PO number in the source document to a new value and export it as a text-selectable PDF, or use a new digital PO in the same layout.

This project uses FastAPI, Jinja, psycopg, bcrypt and Supabase Storage. It uses a small app-managed bcrypt login and hashed server-side sessions in the private Postgres schema. It uses no starter template. Render Free can take about a minute to wake and a paused Supabase Free project can be resumed from its dashboard.

## Troubleshooting

Check */health* for database reachability. If the database is reachable but an approval fails, check the Render request status and the PO's owner and status. A 403 signals a permission issue, a 409 signals a state conflict, and a 503 points to a backend service problem. Render logs contain sanitized messages without connection strings. For an upload problem, check that the private bucket exists and the two storage environment variables are set.
