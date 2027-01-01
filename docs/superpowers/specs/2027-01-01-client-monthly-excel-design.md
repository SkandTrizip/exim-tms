# Client-wise monthly Excel

**Why:** compare clients over time and see where margin is slipping. The current
export is a CSV of the rows on screen, with no monthly split.

**What:** a "Monthly Excel" button in the dashboard's Client-wise view.

- Top block: every client's revenue, cost, margin and margin % for the selected
  months, plus an "All clients" total.
- Below: the same four columns for each month, side by side, one row per client,
  plus an "All clients" row.
- Follows the date range, client and container filters. Future months are left out.
- Settled jobs only, so totals match the dashboard cards.
- Highest revenue first. A month with no business shows a dash. Negatives are red.
- Margin % is total margin / total revenue, never an average of the months.
- Totals and margins are live formulas. The client column stays visible on scroll.
- Downloading needs a login.

**Not included:** periods across two financial years; changes to how economics are
calculated or stored.

**Approaches**
- *Excel built on the server (chosen):* supports the layout, formulas and a login check.
- *CSV in the browser:* cannot hold grouped headers, formatting or formulas.
- *Excel library in the browser:* adds a large script for every dashboard visitor.

**Steps**
1. `client_monthly_export.py`: group settled rows by client and month, write the file.
2. `GET /api/dashboard/client-monthly.xlsx`: same filters as analytics, login required.
3. Button and download in the Client-wise view.
4. Check totals against the dashboard cards.
