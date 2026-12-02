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
| `ZOHO_ACCOUNTS_URL` | Default `https://accounts.zoho.in` |
| `ZOHO_API_BASE` | Default `https://www.zohoapis.in/books/v3` |

Required OAuth scope (minimum): `ZohoBooks.bills.CREATE`, `ZohoBooks.contacts.READ`.

## Vendors in Zoho

Bills need a **vendor contact** in Zoho Books:

- **Shipping line payments** — vendor name matched to accepted quote `shipping_line`.
- **Overhead payments** — vendor matched to `payee_name`, or set `zoho_vendor_id` on the payee master.

## Atlas UI

On **Finance → Payment to Shipping Line**:

- **Book in Zoho** on each shipping payment row and overhead row (when integration is configured).
- Status shows bill number, **Failed** + **Retry**, or **—** if Zoho is not configured.

## API

- `GET /api/zoho/status` — configuration check (no secrets).
- `POST /api/zoho/bills/shipping-payment/{id}?force=false`
- `POST /api/zoho/bills/overhead-payment/{id}?force=false`

Requires logged-in user (Bearer token).

## Idempotency

Reference numbers `TMS-SP-{id}` and `TMS-OV-{id}`. A successful sync stores `zoho_bill_id` on the payable; retries use `?force=true` only when status is not `synced`.