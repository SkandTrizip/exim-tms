# Zoho Books — Bill booking from Atlas

## Environment variables

Add to `.env` (never commit real secrets):

| Variable | Description |
|----------|-------------|
| `ZOHO_CLIENT_ID` | OAuth client id |
| `ZOHO_CLIENT_SECRET` | OAuth client secret |
| `ZOHO_REFRESH_TOKEN` | Long-lived refresh token with Books bill scopes |
| `ZOHO_BOOKS_ORG_ID` | Numeric organization id from Zoho Books settings |
| `ZOHO_AUTO_BOOK_BILLS` | Optional `true` to push bills automatically on payment record |
| `ZOHO_UTR_POLL_INTERVAL_MINUTES` | Optional interval (e.g. `15`) to pull UTR from Zoho for all booked bills |
| `ZOHO_ACCOUNTS_URL` | Default `https://accounts.zoho.in` |
| `ZOHO_API_BASE` | Default `https://www.zohoapis.in/books/v3` |

Required OAuth scope (minimum): `ZohoBooks.bills.CREATE`, `ZohoBooks.bills.READ`, `ZohoBooks.contacts.READ`.

## Vendors in Zoho

Bills need a **vendor contact** in Zoho Books:

- **Shipping line payments** — vendor name matched to accepted quote `shipping_line`.
- **Overhead payments** — vendor matched to `payee_name`, or set `zoho_vendor_id` on the payee master.

## Bill notes (shipping line payments)

Zoho **notes** on shipping-line bills use operational BL / routing text, for example:

`B/L No:-HDMUAMDE23257302, Vessel/Voyage-SSL GUJARAT Voy- 0214W-HO, POL-HAZIRA, INDIA,  POD-SOUTHAMPTON`

Sources: shipment status (master B/L, vessel, voyage, POL, POD), then accepted quote ports, then enquiry defaults. If none of these are set, notes fall back to job number and vendor.

## Atlas UI

On **Finance → Payment to Shipping Line**:

- **Book in Zoho** on each shipping payment row and overhead row (when integration is configured).
- Status shows bill number, **Failed** + **Retry**, or **—** if Zoho is not configured.

## UTR sync (Zoho → Atlas)

After a bill exists in Zoho, finance records the **vendor payment** in Zoho Books (reference number = bank UTR). Atlas can pull those references into the payable row:

- **Per row:** **Sync UTR** next to the green Zoho badge on Finance.
- **Bulk:** `POST /api/zoho/bills/sync-utr?limit=200`
- **Background poll:** set `ZOHO_UTR_POLL_INTERVAL_MINUTES=15` on the API server.

UTRs from Zoho are **merged** with UTRs already entered in Atlas (nothing is deleted). Shipping payments store multiple UTRs in the existing array columns.

## API

- `GET /api/zoho/status` — configuration check (no secrets).
- `POST /api/zoho/bills/shipping-payment/{id}?force=false`
- `POST /api/zoho/bills/overhead-payment/{id}?force=false`
- `POST /api/zoho/bills/shipping-payment/{id}/sync-utr`
- `POST /api/zoho/bills/overhead-payment/{id}/sync-utr`
- `POST /api/zoho/bills/sync-utr?limit=200`

Requires logged-in user (Bearer token).

## Idempotency

Reference numbers `TMS-SP-{id}` and `TMS-OV-{id}`. A successful sync stores `zoho_bill_id` on the payable; retries use `?force=true` only when status is not `synced`.