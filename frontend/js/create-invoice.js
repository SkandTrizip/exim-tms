let enquiryId = null;
let clientData = null;
let creditPeriod = 0;
let hasSavedInvoice = false;
let additionalDocs = [];
let zohoBookInFlight = false;
/** @type {'standard'|'dual_usd_inr'} */
let customerInvoicingType = 'standard';
let bookingCancelledForTrip = false;
let proformaMode = false;
let recordedInvoiceId = null;
let zohoReceivablesEnabled = false;
let lastZohoSyncStatus = null;
let lastZohoSyncError = null;
/**
 * Strip the branch suffix from a client name for invoicing.
 * "Acme Corp_Mumbai" → "Acme Corp"
 * "Acme Corp_Main"   → "Acme Corp"
 * "Acme Corp"        → "Acme Corp"  (no change)
 */
function stripBranchSuffix(name) {
    if (!name) return '';
    if (name.includes('_')) return name.rsplit ? name.rsplit('_', 1)[0] : name.substring(0, name.lastIndexOf('_'));
    return name;
}

/** Customer Invoice No. is taken from Shipper Invoice No. (SI) on Upload & Track. */
function syncCustomerInvoiceFromShipper(shipperInv) {
    const el = document.getElementById('customer_invoice_no');
    if (!el) return;
    const val = (shipperInv || '').trim();
    if (el.tagName === 'INPUT') {
        el.value = val;
    } else {
        el.textContent = val || '---';
    }
}

function isAtlasPendingInvoiceNumber(value) {
    const text = (value || '').trim();
    return text.startsWith('ATLAS-');
}

/** Canonical invoice number for display and PDFs (from Zoho, not internal placeholders). */
function isLegacyLpeInvoiceNumber(value) {
    return /^LPE\/\d{2}-\d{2}\//i.test((value || '').trim());
}

function effectiveInvoiceNumber(invData) {
    if (invData) {
        const zoho = (invData.zoho_invoice_number || '').trim();
        if (zoho) return zoho;
        const booked = !!(invData.zoho_books_invoice_id || '').trim();
        const inv = (invData.invoice_number || '').trim();
        if (inv && !isAtlasPendingInvoiceNumber(inv) && !(isLegacyLpeInvoiceNumber(inv) && !booked)) {
            return inv;
        }
        return '';
    }
    const fromInput = getInvoiceNumberForDisplay();
    if (
        fromInput
        && fromInput !== 'Pending Zoho booking'
        && !isAtlasPendingInvoiceNumber(fromInput)
    ) {
        return fromInput;
    }
    return '';
}

function setInvoiceNumberDisplay(number, { pendingZoho = false } = {}) {
    const invInput = document.getElementById('invoice_number');
    const zohoNo = document.getElementById('zoho_invoice_number');
    const val = (number || '').trim();
    if (val) {
        setBaseInvoiceNumber(val);
        if (zohoNo) zohoNo.value = val;
        return;
    }
    if (invInput) {
        invInput.dataset.baseNumber = '';
        invInput.value = pendingZoho ? 'Pending Zoho booking' : '';
        invInput.readOnly = true;
    }
    if (zohoNo && !val) zohoNo.value = '';
}

function getBaseInvoiceNumber() {
    const invInput = document.getElementById('invoice_number');
    if (!invInput) return '';
    return (invInput.dataset.baseNumber || invInput.value || '').trim();
}

function setBaseInvoiceNumber(number) {
    const invInput = document.getElementById('invoice_number');
    if (!invInput) return;
    const base = (number || '').trim();
    invInput.dataset.baseNumber = base;
    invInput.dataset.original = base;
    applyInvoiceNumberForItemType();
}

function getInvoiceNumberForDisplay() {
    const invInput = document.getElementById('invoice_number');
    if (!invInput) return '';
    return (invInput.value || '').trim();
}

function applyInvoiceNumberForItemType() {
    const invInput = document.getElementById('invoice_number');
    if (!invInput) return;
    const base = getBaseInvoiceNumber();
    if (!base) {
        invInput.value = '';
        return;
    }
    invInput.value = base;
}

function clearInvoiceNumberFields() {
    const invInput = document.getElementById('invoice_number');
    if (!invInput) return;
    invInput.readOnly = false;
    invInput.value = '';
    invInput.dataset.baseNumber = '';
    invInput.dataset.original = '';
}

function clearIrnField() {
    const irnInput = document.getElementById('irn_val');
    if (irnInput) irnInput.value = '';
}

function clearZohoFields() {
    const zohoNo = document.getElementById('zoho_invoice_number');
    const zohoDate = document.getElementById('zoho_invoice_date');
    if (zohoNo) zohoNo.value = '';
    if (zohoDate) zohoDate.value = '';
}

function applyZohoFieldsFromInvoice(invData) {
    const zohoDate = document.getElementById('zoho_invoice_date');
    const displayNo = effectiveInvoiceNumber(invData);
    setInvoiceNumberDisplay(displayNo, {
        pendingZoho: !!invData && !displayNo && (invData.invoice_number_pending_zoho || isAtlasPendingInvoiceNumber(invData.invoice_number)),
    });
    if (zohoDate) zohoDate.value = invData?.zoho_invoice_date || '';
    if (invData?.id) recordedInvoiceId = invData.id;
    lastZohoSyncStatus = invData?.zoho_sync_status || null;
    lastZohoSyncError = invData?.zoho_sync_error || null;
    updateInvoiceStatusPill();
    renderZohoArSyncPanel(invData);
}

async function loadZohoReceivablesStatus() {
    const panel = document.getElementById('zohoArSyncPanel');
    try {
        const token = localStorage.getItem('token') || '';
        const headers = token ? { Authorization: `Bearer ${token}` } : {};
        const res = await fetch(`${CONFIG.API_URL}/api/zoho/status`, { headers });
        if (res.ok) {
            const data = await res.json();
            zohoReceivablesEnabled = !!data.receivables_enabled;
        }
    } catch (_) {
        zohoReceivablesEnabled = false;
    }
    if (panel) panel.hidden = !zohoReceivablesEnabled;
}

function isMainInvoiceType(itemType) {
    const t = String(itemType || getSelectedItemType() || 'all').toLowerCase();
    return t === 'all' || t === 'main';
}

function supplementaryActionsHtml() {
    if (!isMainInvoiceType()) return '';
    return (
        `<button type="button" class="btn btn-outline" onclick="startSupplementaryInvoiceFlow()">` +
        `<i class="fas fa-plus-circle" aria-hidden="true"></i> Raise supplementary invoice</button>`
    );
}

function renderZohoArSyncPanel(invData) {
    const inner = document.getElementById('zohoArSyncInner');
    if (!inner || !zohoReceivablesEnabled) return;

    const invoiceId = invData?.id || recordedInvoiceId;
    const itemType = invData?.item_type || getSelectedItemType();
    const isAdditional = String(itemType || '').toLowerCase() === 'additional';

    if (!invoiceId) {
        inner.innerHTML = '<span style="color:var(--text-tertiary);">Book in Zoho after you record the invoice.</span>';
        return;
    }

    const st = String(invData?.zoho_sync_status || '').toLowerCase();
    const zohoNo = escapeHtml(invData?.zoho_invoice_number || invData?.zoho_books_invoice_id || '');
  const cnNo = escapeHtml(invData?.zoho_credit_note_number || '');

    if (st === 'credited') {
        inner.innerHTML =
            `<span class="ci-zoho-ar-badge ci-zoho-ar-badge--synced">Credit note raised${cnNo ? ` · ${cnNo}` : ''}</span>` +
            `<div class="ci-zoho-ar-actions">${supplementaryActionsHtml()}</div>`;
        return;
    }
    if (st === 'cancelled') {
        inner.innerHTML =
            `<span class="ci-zoho-ar-badge ci-zoho-ar-badge--failed">Cancelled in Zoho</span>` +
            `<div class="ci-zoho-ar-actions">${supplementaryActionsHtml()}</div>`;
        return;
    }
    if (st === 'synced') {
        const hasIrn = !!((invData?.irn || document.getElementById('irn_val')?.value || '').trim());
        inner.innerHTML =
            `<span class="ci-zoho-ar-badge ci-zoho-ar-badge--synced">Booked in Zoho${zohoNo ? ` · ${zohoNo}` : ''}</span>` +
            `<div class="ci-zoho-ar-actions">` +
            `<button type="button" class="btn btn-outline" onclick="syncIrnFromZoho(false)">${hasIrn ? 'Refresh IRN from Zoho' : 'Sync IRN from Zoho'}</button>` +
            `<button type="button" class="btn btn-outline" onclick="confirmVoidZohoInvoice()">Cancel in Zoho</button>` +
            `<button type="button" class="btn btn-outline" onclick="confirmZohoCreditNote()">Raise credit note</button>` +
            supplementaryActionsHtml() +
            `</div>`;
        return;
    }
    if (st === 'failed') {
        const err = escapeHtml(invData?.zoho_sync_error || 'Sync failed');
        inner.innerHTML =
            `<span class="ci-zoho-ar-badge ci-zoho-ar-badge--failed" title="${err}">Zoho booking failed</span> ` +
            `<button type="button" class="btn btn-primary" style="padding:4px 10px;font-size:11px;margin-left:8px;" onclick="pushInvoiceToZoho(true)">Retry Zoho</button>` +
            `<p class="ci-zoho-ar-error" style="margin:8px 0 0;font-size:12px;color:var(--text-secondary);">${err}</p>` +
            `<p style="margin:6px 0 0;font-size:11px;color:var(--text-tertiary);">Invoice is saved in Atlas only until Zoho books successfully.</p>`;
        return;
    }
    if (st === 'pending' || st === 'queued') {
        inner.innerHTML =
            `<span class="ci-zoho-ar-badge ci-zoho-ar-badge--pending">Booking in Zoho…</span>` +
            `<p style="margin:8px 0 0;font-size:12px;color:var(--text-secondary);">` +
            `Auto-booking is running. Refresh shortly — do not book again or Zoho may get a duplicate invoice.</p>` +
            (isAdditional ? '' : `<div class="ci-zoho-ar-actions" style="margin-top:8px;">${supplementaryActionsHtml()}</div>`);
        return;
    }
    const bookLabel = isAdditional ? 'Book supplementary in Zoho' : 'Book in Zoho';
    inner.innerHTML =
        `<span class="ci-zoho-ar-badge ci-zoho-ar-badge--pending">Not in Zoho yet</span> ` +
        `<button type="button" class="btn btn-primary" style="padding:4px 10px;font-size:11px;margin-left:8px;" onclick="pushInvoiceToZoho(false)">${escapeHtml(bookLabel)}</button>` +
        (isAdditional ? '' : `<div class="ci-zoho-ar-actions" style="margin-top:8px;">${supplementaryActionsHtml()}</div>`);
}

async function pushInvoiceToZoho(forceRetry) {
    const id = recordedInvoiceId;
    if (!id) {
        if (typeof showModal === 'function') showModal('Record first', 'Save the invoice in Atlas before booking in Zoho.', 'warning');
        else alert('Save the invoice first.');
        return;
    }
    if (zohoBookInFlight) return;
    const st = String(lastZohoSyncStatus || '').toLowerCase();
    if (st === 'pending' || st === 'queued') {
        if (typeof showModal === 'function') {
            showModal('Please wait', 'Zoho booking is already in progress. Refresh in a few seconds.', 'info');
        }
        return;
    }
    if (st === 'synced') {
        await refreshInvoiceDetailsForSelection();
        return;
    }
    zohoBookInFlight = true;
    const token = localStorage.getItem('token') || '';
    const headers = token
        ? { Authorization: `Bearer ${token}` }
        : {};
    const qs = forceRetry ? '?force=true' : '';
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/zoho/invoices/atlas/${id}${qs}`, {
            method: 'POST',
            headers,
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            const msg = body.detail || 'Could not book invoice in Zoho.';
            if (typeof showModal === 'function') showModal('Zoho booking failed', msg, 'error');
            else alert(msg);
            await refreshInvoiceDetailsForSelection();
            return;
        }
        const notes = body.notes_preview ? `<br><small>${escapeHtml(body.notes_preview)}</small>` : '';
        if (typeof showModal === 'function') {
            showModal(
                'Booked in Zoho',
                `Invoice created in Zoho Books${body.zoho_invoice_number ? ` (${escapeHtml(body.zoho_invoice_number)})` : ''}.${notes}`,
                'success'
            );
        }
        if (body.zoho_invoice_number) {
            setInvoiceNumberDisplay(body.zoho_invoice_number);
        }
        await refreshInvoiceDetailsForSelection();
    } catch (e) {
        console.error(e);
        if (typeof showModal === 'function') showModal('Error', 'Network error while booking in Zoho.', 'error');
        else alert('Network error');
    } finally {
        zohoBookInFlight = false;
    }
}

async function syncIrnFromZoho(forceReplace) {
    const id = recordedInvoiceId;
    if (!id) {
        if (typeof showModal === 'function') showModal('Record first', 'Save and book the invoice in Zoho before syncing IRN.', 'warning');
        else alert('Save and book in Zoho first.');
        return;
    }
    const existing = (document.getElementById('irn_val')?.value || '').trim();
    const force = !!forceReplace;
    const token = localStorage.getItem('token') || '';
    const headers = token ? { Authorization: `Bearer ${token}` } : {};
    const qs = force ? '?force=true' : '';
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/zoho/invoices/atlas/${id}/sync-irn${qs}`, {
            method: 'POST',
            headers,
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            const msg = body.detail || 'Could not sync IRN from Zoho.';
            if (!force && existing && /different IRN/i.test(String(msg))) {
                if (confirm(msg + '\n\nReplace Freight IRN from Zoho?')) {
                    await syncIrnFromZoho(true);
                }
                return;
            }
            if (typeof showModal === 'function') showModal('IRN sync failed', msg, 'error');
            else alert(msg);
            return;
        }
        if (body.irn) {
            const irnInput = document.getElementById('irn_val');
            if (irnInput) irnInput.value = body.irn;
        }
        const title = body.updated ? 'IRN synced' : 'IRN up to date';
        const msg = body.message || (body.irn ? `Freight IRN: ${body.irn}` : 'No change.');
        if (typeof showModal === 'function') showModal(title, escapeHtml(msg), 'success');
        await refreshInvoiceDetailsForSelection();
    } catch (e) {
        console.error(e);
        if (typeof showModal === 'function') showModal('Error', 'Network error while syncing IRN.', 'error');
    }
}

async function zohoInvoiceAction(pathSuffix, successTitle, successMessage) {
    const id = recordedInvoiceId;
    if (!id) return;
    const token = localStorage.getItem('token') || '';
    const headers = token ? { Authorization: `Bearer ${token}` } : {};
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/zoho/invoices/atlas/${id}/${pathSuffix}`, {
            method: 'POST',
            headers,
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            const msg = body.detail || 'Request failed.';
            if (typeof showModal === 'function') showModal('Zoho', msg, 'error');
            else alert(msg);
            await refreshInvoiceDetailsForSelection();
            return;
        }
        if (typeof showModal === 'function') showModal(successTitle, successMessage, 'success');
        await refreshInvoiceDetailsForSelection();
    } catch (e) {
        console.error(e);
        if (typeof showModal === 'function') showModal('Error', 'Network error.', 'error');
    }
}

function confirmVoidZohoInvoice() {
    const run = () => zohoInvoiceAction('void', 'Cancelled in Zoho', 'The invoice was voided in Zoho Books.');
    if (typeof showModal === 'function') {
        showModal(
            'Cancel invoice in Zoho?',
            'This voids the invoice in Zoho Books. You cannot undo this from Atlas.',
            'warning',
            run
        );
    } else if (confirm('Cancel this invoice in Zoho?')) {
        run();
    }
}

function confirmZohoCreditNote() {
    const run = () => zohoInvoiceAction(
        'credit-note',
        'Credit note raised',
        'A credit note was created in Zoho Books for the full invoice amount.'
    );
    if (typeof showModal === 'function') {
        showModal(
            'Raise credit note in Zoho?',
            'Creates a full credit note against this Zoho invoice (same charge lines).',
            'info',
            run
        );
    } else if (confirm('Raise credit note in Zoho?')) {
        run();
    }
}

async function startSupplementaryInvoiceFlow() {
    const typeEl = document.getElementById('invoice_item_type');
    if (typeEl) {
        typeEl.value = 'additional';
        syncInvoiceCurrencyModeVisibility();
        await refreshInvoiceDetailsForSelection();
        await fetchInvoiceRatesPreview();
    }
    const addRow = document.getElementById('additionalInvoiceRefRow');
    if (addRow) addRow.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if (typeof showModal === 'function') {
        showModal(
            'Supplementary invoice',
            'Select the <strong>Additional Invoice Ref</strong>, record the invoice in Atlas, then use <strong>Book supplementary in Zoho</strong>.',
            'info'
        );
    }
}

window.pushInvoiceToZoho = pushInvoiceToZoho;
window.syncIrnFromZoho = syncIrnFromZoho;
window.confirmVoidZohoInvoice = confirmVoidZohoInvoice;
window.confirmZohoCreditNote = confirmZohoCreditNote;
window.startSupplementaryInvoiceFlow = startSupplementaryInvoiceFlow;

function updateInvoiceStatusPill() {
    const pill = document.getElementById('invoiceStatusPill');
    if (!pill) return;
    if (!hasSavedInvoice) {
        pill.textContent = 'Pending';
        pill.className = 'ci-status-pill ci-status-pill--pending';
        return;
    }
    const st = String(lastZohoSyncStatus || '').toLowerCase();
    if (st === 'failed') {
        pill.textContent = 'Recorded · Zoho failed';
        pill.className = 'ci-status-pill ci-status-pill--pending';
        pill.title = (lastZohoSyncError || 'Zoho booking failed').trim();
        return;
    }
    if (st === 'synced') {
        const irn = (document.getElementById('irn_val')?.value || '').trim();
        pill.textContent = irn ? 'Recorded · In Zoho · IRN' : 'Recorded · In Zoho';
        pill.className = 'ci-status-pill ci-status-pill--recorded';
        pill.title = irn ? '' : 'Sync IRN: Atlas pushes the invoice to IRP in Zoho, then copies the IRN here';
        return;
    }
    if (st === 'pending') {
        pill.textContent = 'Recorded · Booking Zoho…';
        pill.className = 'ci-status-pill ci-status-pill--pending';
        pill.title = '';
        return;
    }
    pill.textContent = 'Recorded';
    pill.className = 'ci-status-pill ci-status-pill--recorded';
    pill.title = zohoReceivablesEnabled ? 'Saved in Atlas — book in Zoho if not auto-booked' : '';
}

function escapeHtml(text) {
    return String(text ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function renderPartyAddressHtml(name, addressLine, gstNo = '') {
    const gst = (gstNo || '').trim();
    const gstBlock = gst
        ? `<div class="ci-party-meta"><span class="ci-party-meta-label">GST</span>${escapeHtml(gst)}</div>`
        : '';
    const addr = (addressLine || '').trim() || '—';
    return (
        `<div class="ci-party-name">${escapeHtml((name || '').trim() || '—')}</div>` +
        `<div class="ci-party-lines">${escapeHtml(addr)}</div>` +
        gstBlock
    );
}

function formatPreviewMoney(amount, currencyLabel) {
    const n = Number(amount);
    const safe = Number.isFinite(n) ? n : 0;
    const formatted = new Intl.NumberFormat('en-IN', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    }).format(safe);
    const sym = (currencyLabel || 'INR').toUpperCase() === 'USD' ? '$' : '₹';
    return `${sym}${formatted}`;
}

function buildRatesPreviewParams() {
    const params = new URLSearchParams();
    params.set('item_type', getSelectedItemType());
    const cm = getSelectedCurrencyMode();
    if (cm) params.set('currency_mode', cm);
    if (getSelectedItemType() === 'additional') {
        const docId = getSelectedAdditionalDocId();
        if (docId) params.set('additional_doc_id', String(docId));
    }
    const roe = getManualUsdRoe();
    if (roe != null) params.set('usd_roe', String(roe));
    return params;
}

function zohoItemDescriptionCell(itemDescription, chargeDescription) {
    const item = (itemDescription || '').trim();
    const charge = (chargeDescription || '').trim();
    const otherMatch = /^Other Charges \((.+)\)$/i.exec(item);
    if (otherMatch) {
        return (
            `<span class="ci-zoho-item-title">${escapeHtml('Other Charges')}</span>` +
            `<div class="ci-zoho-item-sub">${escapeHtml(otherMatch[1])}</div>`
        );
    }
    const title = escapeHtml(item || charge || 'Charge');
    if (charge && charge !== item) {
        return (
            `<span class="ci-zoho-item-title">${title}</span>` +
            `<div class="ci-zoho-item-sub">${escapeHtml(charge)}</div>`
        );
    }
    return `<span class="ci-zoho-item-title">${title}</span>`;
}

function renderZohoBookingPreview(data) {
    const wrap = document.getElementById('zohoPreviewTableWrap');
    const body = document.getElementById('zohoPreviewTableBody');
    const totalsEl = document.getElementById('zohoPreviewTotals');
    const empty = document.getElementById('zohoPreviewEmpty');

    if (!wrap || !body || !totalsEl || !empty) return;

    wrap.hidden = true;
    totalsEl.hidden = true;
    empty.hidden = true;
    body.innerHTML = '';

    if (!data || data.error) {
        empty.hidden = false;
        empty.textContent = data?.error || 'Line items could not be loaded.';
        return;
    }

    if (data.roe_required) {
        empty.hidden = false;
        empty.textContent = 'Enter USD ROE above to preview USD charge lines for Zoho booking.';
        return;
    }

    const lines = data.lines || [];
    const itemType = getSelectedItemType();
    if (itemType === 'additional' && !getSelectedAdditionalDocId()) {
        empty.hidden = false;
        empty.textContent = 'Select an Additional Invoice Ref to preview line items.';
        return;
    }

    if (!lines.length) {
        empty.hidden = false;
        empty.textContent = 'No billable charge lines for this invoice selection.';
        return;
    }

    const currencyLabel = data.currency_label || 'INR';
    const gstApplicable = data.gst_applicable !== false;

    const moneyCurr = currencyLabel;
    body.innerHTML = lines
        .map((line) => {
            const igstPct = line.igst_percent ?? 0;
            const igstCell = gstApplicable
                ? `${formatPreviewMoney(line.igst_amount, moneyCurr)} (${igstPct}%)`
                : '—';
            const lineAmt = line.taxable_amount ?? line.amount;
            const calc = (line.calc_label || '').trim();
            const descCell = zohoItemDescriptionCell(line.item_description, line.charge_description)
                + (calc
                    ? `<div class="ci-zoho-item-sub">${escapeHtml(calc)}</div>`
                    : '');
            return `<tr>
                <td>${line.index}</td>
                <td>${descCell}</td>
                <td>${escapeHtml(line.hsn_sac || '—')}</td>
                <td>${escapeHtml(line.qty_label || String(line.quantity ?? ''))}</td>
                <td>${formatPreviewMoney(line.rate, moneyCurr)}</td>
                <td>${igstCell}</td>
                <td>${formatPreviewMoney(lineAmt, moneyCurr)}</td>
            </tr>`;
        })
        .join('');

    const totals = data.totals || {};
    totalsEl.innerHTML = `
        <div class="ci-zoho-totals-row">
            <span>Total taxable (ex-GST)</span>
            <span>${formatPreviewMoney(totals.taxable, currencyLabel)}</span>
        </div>
        <div class="ci-zoho-totals-row">
            <span>${gstApplicable ? 'IGST' : 'GST (not applicable)'}</span>
            <span>${gstApplicable ? formatPreviewMoney(totals.igst, currencyLabel) : '—'}</span>
        </div>
        <div class="ci-zoho-totals-row ci-zoho-totals-row--grand">
            <span>Net payable (incl. GST)</span>
            <span>${formatPreviewMoney(totals.grand_total, currencyLabel)}</span>
        </div>
    `;

    wrap.hidden = false;
    totalsEl.hidden = false;
}

async function prepareNewAdditionalInvoiceForm() {
    hasSavedInvoice = false;
    clearInvoiceNumberFields();
    clearIrnField();
    clearZohoFields();
    updateInvoiceStatusPill();
}

function fieldDisplayValue(value) {
    const text = (value == null ? '' : String(value)).trim();
    return text;
}

function setFieldText(id, value, emptyDisplay = '---') {
    const el = document.getElementById(id);
    if (!el) return;
    const text = fieldDisplayValue(value);
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
        el.value = text;
        return;
    }
    el.textContent = text || emptyDisplay;
}

function replaceValueWithInput(id, { type = 'text', placeholder = '' } = {}) {
    const el = document.getElementById(id);
    if (!el || el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return el;
    const input = document.createElement('input');
    input.type = type;
    input.id = id;
    input.className = 'manual-input';
    if (placeholder) input.placeholder = placeholder;
    const raw = (el.textContent || '').trim();
    input.value = (raw === '---' || raw === '-' || raw === '—') ? '' : raw;
    el.replaceWith(input);
    return input;
}

function isoDateFromValue(value) {
    if (!value) return '';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return '';
    return d.toISOString().split('T')[0];
}

function applyProformaMode() {
    if (!proformaMode) return;
    document.body.classList.add('is-proforma');
    document.title = 'Proforma Invoice - ATLAS EXIM';
    const back = document.getElementById('ciBackBtn');
    if (back) back.innerHTML = '<i class="fas fa-arrow-left"></i> Back to Quotes';
    const pill = document.getElementById('invoiceStatusPill');
    if (pill) {
        pill.textContent = 'Proforma';
        pill.className = 'ci-status-pill';
    }
    const prefixTitle = document.getElementById('ciPrefixTitle');
    if (prefixTitle) prefixTitle.textContent = 'BL and shipment details';
    const chargesTitle = document.getElementById('ciChargesTitle');
    if (chargesTitle) chargesTitle.textContent = 'Quote charges (same as tax invoice)';
    const recordBtn = document.getElementById('recordInvoiceBtn');
    if (recordBtn) {
        recordBtn.hidden = true;
        recordBtn.style.display = 'none';
    }
    const pdfWrap = document.getElementById('pdfDropdownWrap');
    if (pdfWrap) {
        pdfWrap.hidden = true;
        pdfWrap.style.display = 'none';
    }
    const proformaBtn = document.getElementById('proformaDownloadBtn');
    if (proformaBtn) {
        proformaBtn.hidden = false;
        proformaBtn.style.display = '';
    }
    const zohoPanel = document.getElementById('zohoArSyncPanel');
    if (zohoPanel) zohoPanel.hidden = true;
    document.getElementById('invoice_number')?.closest('.form-row')?.setAttribute('hidden', '');
    document.getElementById('irn_val')?.closest('.form-row')?.setAttribute('hidden', '');
    document.getElementById('zoho_invoice_number')?.closest('.form-row')?.setAttribute('hidden', '');
    document.getElementById('zoho_invoice_date')?.closest('.form-row')?.setAttribute('hidden', '');
    document.getElementById('invoice_item_type')?.closest('.form-row')?.setAttribute('hidden', '');
    const banner = document.getElementById('bookingCancelledInvoiceBanner');
    if (banner) banner.hidden = true;

    [
        ['consignee_val', { placeholder: 'Consignee' }],
        ['origin_val', { placeholder: 'Port of origin' }],
        ['dest_val', { placeholder: 'Final destination' }],
        ['vessel_val', { placeholder: 'Vessel' }],
        ['voyage_val', { placeholder: 'Voyage' }],
        ['etd_val', { type: 'date' }],
        ['eta_val', { type: 'date' }],
        ['shipper_inv_no', { placeholder: 'Shipper invoice no.' }],
        ['master_no_val', { placeholder: 'Master / BL number' }],
        ['customer_invoice_no', { placeholder: 'Customer invoice / SI no.' }],
    ].forEach(([id, opts]) => replaceValueWithInput(id, opts));
}

function applyBookingCancelledInvoiceMode() {
    if (proformaMode) return;
    const banner = document.getElementById('bookingCancelledInvoiceBanner');
    const typeEl = document.getElementById('invoice_item_type');
    if (!typeEl) return;
    if (bookingCancelledForTrip) {
        if (banner) banner.hidden = false;
        typeEl.value = 'additional';
        Array.from(typeEl.options || []).forEach((opt) => {
            opt.disabled = opt.value !== 'additional';
        });
    } else if (banner) {
        banner.hidden = true;
        Array.from(typeEl.options || []).forEach((opt) => {
            opt.disabled = false;
        });
    }
}

function getCustomerInvoiceNo() {
    const el = document.getElementById('customer_invoice_no');
    if (!el) return '';
    if (el.tagName === 'INPUT') return (el.value || '').trim();
    const text = (el.textContent || '').trim();
    return text === '---' ? '' : text;
}

document.addEventListener('DOMContentLoaded', async function () {
    const urlParams = new URLSearchParams(window.location.search);
    enquiryId = urlParams.get('enquiry_id');
    const presetItemType = (urlParams.get('item_type') || '').trim();
    const presetAdditionalDocId = (urlParams.get('additional_doc_id') || '').trim();
    const presetCurrencyMode = (urlParams.get('currency_mode') || '').trim().toLowerCase();
    proformaMode = urlParams.get('proforma') === '1';

    if (!enquiryId) {
        alert('No enquiry ID found');
        window.location.href = proformaMode ? '/#quotes' : '/#finance';
        return;
    }
    applyProformaMode();

    // Set default invoice date to today
    const today = new Date();
    document.getElementById('invoice_date').value = today.toISOString().split('T')[0];

    // Set default Place of Supply
    document.getElementById('place_of_supply').value = '06AAFCL3674H1ZE/Gurugram';

    if (presetItemType) {
        const typeEl = document.getElementById('invoice_item_type');
        if (typeEl) typeEl.value = presetItemType;
    }

    if (!proformaMode) await loadZohoReceivablesStatus();
    await fetchAllData({ presetAdditionalDocId, presetCurrencyMode });

    document.getElementById('invoice_date').addEventListener('change', function () {
        calculateDueDate();
    });

    // Reload saved invoice per type (additional always gets a fresh number + empty IRN until saved)
    document.getElementById('invoice_item_type').addEventListener('change', async function () {
        syncInvoiceCurrencyModeVisibility();
        await refreshInvoiceDetailsForSelection();
    });

    const currencyModeEl = document.getElementById('invoice_currency_mode');
    if (currencyModeEl) {
        currencyModeEl.addEventListener('change', async function () {
            syncInvoiceCurrencyModeVisibility();
            await refreshInvoiceDetailsForSelection();
        });
    }

    const usdRoeEl = document.getElementById('invoice_usd_roe');
    if (usdRoeEl) {
        let roeTimer = null;
        usdRoeEl.addEventListener('input', function () {
            clearTimeout(roeTimer);
            roeTimer = setTimeout(() => fetchInvoiceRatesPreview(), 400);
        });
    }
});

function normalizeCustomerInvoicingType(raw) {
    const val = (raw || 'standard').trim().toLowerCase();
    return val === 'dual_usd_inr' ? 'dual_usd_inr' : 'standard';
}

function isDualInvoicingClient() {
    return customerInvoicingType === 'dual_usd_inr';
}

function syncInvoiceCurrencyModeVisibility() {
    const row = document.getElementById('invoiceCurrencyModeRow');
    const select = document.getElementById('invoice_currency_mode');
    if (!row || !select) return;
    const show = isDualInvoicingClient() && getSelectedItemType() !== 'additional';
    row.style.display = show ? '' : 'none';
    syncUsdRoeRowVisibility();
}

function syncUsdRoeRowVisibility() {
    const roeRow = document.getElementById('invoiceUsdRoeRow');
    if (!roeRow) return;
    const showUsdRoe = getSelectedCurrencyMode() === 'usd';
    roeRow.style.display = showUsdRoe ? '' : 'none';
}

function getSelectedCurrencyMode() {
    if (!isDualInvoicingClient() || getSelectedItemType() === 'additional') return null;
    const raw = (document.getElementById('invoice_currency_mode')?.value || 'inr').trim().toLowerCase();
    return raw === 'usd' ? 'usd' : 'inr';
}

/** Manual USD→INR ROE for the PDF / record; null when empty/invalid (no live API fallback). */
function getManualUsdRoe() {
    if (getSelectedCurrencyMode() !== 'usd') return null;
    const raw = (document.getElementById('invoice_usd_roe')?.value || '').trim();
    if (!raw) return null;
    const val = parseFloat(raw);
    if (!Number.isFinite(val) || val <= 0) return null;
    return Math.round(val * 100) / 100;
}

function requireManualUsdRoe(actionLabel = 'continue') {
    if (getSelectedCurrencyMode() !== 'usd') return true;
    if (getManualUsdRoe() != null) return true;
    const msg = `Enter USD ROE before you ${actionLabel}. The rate is saved with the invoice and is not fetched from the live API.`;
    if (typeof showModal === 'function') showModal('USD ROE Required', msg, 'warning');
    else alert(msg);
    document.getElementById('invoice_usd_roe')?.focus();
    return false;
}

async function refreshUsdRoeFromApi({ onlyIfEmpty = false } = {}) {
    const input = document.getElementById('invoice_usd_roe');
    if (!input || getSelectedCurrencyMode() !== 'usd') return;
    if (onlyIfEmpty && (input.value || '').trim()) return;

    const invDate = (document.getElementById('invoice_date')?.value || '').trim();
    const params = new URLSearchParams();
    if (invDate) params.set('date', invDate);
    const qs = params.toString();
    const btn = document.getElementById('invoiceUsdRoeRefreshBtn');
    if (btn) {
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
    }
    try {
        const res = await fetch(
            `${CONFIG.API_URL}/api/exchange-rate/rate?currency=USD&target=INR${qs ? `&${qs}` : ''}`
        );
        if (!res.ok) return;
        const data = await res.json();
        const rate = parseFloat(data?.rate);
        if (Number.isFinite(rate) && rate > 0) {
            input.value = String(Math.round(rate * 100) / 100);
            await fetchInvoiceRatesPreview();
        }
    } catch (err) {
        console.warn('USD ROE API refresh failed:', err);
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
        }
    }
}

async function fetchAllData({ presetAdditionalDocId, presetCurrencyMode } = {}) {
    try {
        const [enquiryRes, statusRes, clientRes, quotesRes] = await Promise.all([
            fetch(`${CONFIG.API_URL}/api/enquiry/${enquiryId}`),
            fetch(`${CONFIG.API_URL}/api/tracking/status/${enquiryId}`),
            fetch(`${CONFIG.API_URL}/api/client/master/by-enquiry/${enquiryId}`),
            fetch(`${CONFIG.API_URL}/api/quotes/enquiry/${enquiryId}`),
        ]);

        let enquiry = null;
        if (enquiryRes.ok) {
            enquiry = await enquiryRes.json();
            document.getElementById('job_no_val').textContent = enquiry.enquiry_number;
            document.getElementById('job_date_val').textContent = new Date(enquiry.created_at).toLocaleDateString();
            const summaryJob = document.getElementById('summaryJobNo');
            if (summaryJob) summaryJob.textContent = enquiry.enquiry_number || '—';
        }

        if (statusRes.ok) {
            const status = await statusRes.json();
            if (status) {
                bookingCancelledForTrip = !!status.booking_cancelled_at;
                applyBookingCancelledInvoiceMode();
                const originPort = status.port_of_origin || enquiry?.origin || '';
                const destPort = status.final_destination || enquiry?.destination || '';
                const vesselName = status.vessel || enquiry?.vessel || '';
                const voyageNo = status.voyage || enquiry?.voyage_no || '';
                setFieldText('consignee_val', status.consignee);
                setFieldText('origin_val', originPort);
                setFieldText('dest_val', destPort);
                setFieldText('vessel_val', vesselName);
                setFieldText('voyage_val', voyageNo);
                const vesselShort = [vesselName, voyageNo].filter(Boolean).join(' / ');
                const summaryVessel = document.getElementById('summaryVessel');
                if (summaryVessel) summaryVessel.textContent = vesselShort || '—';
                const summaryOrigin = document.getElementById('summaryOrigin');
                const summaryDest = document.getElementById('summaryDestination');
                if (summaryOrigin) summaryOrigin.textContent = originPort || '—';
                if (summaryDest) summaryDest.textContent = destPort || '—';
                if (proformaMode) {
                    setFieldText('etd_val', isoDateFromValue(status.etd));
                    setFieldText('eta_val', isoDateFromValue(status.eta));
                } else {
                    setFieldText('etd_val', status.etd ? new Date(status.etd).toLocaleDateString() : '');
                    setFieldText('eta_val', status.eta ? new Date(status.eta).toLocaleDateString() : '');
                }
                const shipperInv = (status.si_number || '').trim();
                setFieldText('shipper_inv_no', shipperInv);
                setFieldText('master_no_val', status.master_number);
                syncCustomerInvoiceFromShipper(shipperInv);
            }
        } else if (enquiry && proformaMode) {
            setFieldText('origin_val', enquiry.origin);
            setFieldText('dest_val', enquiry.destination);
            setFieldText('vessel_val', enquiry.vessel);
            setFieldText('voyage_val', enquiry.voyage_no);
        }

        if (quotesRes.ok) {
            const quotes = await quotesRes.json();
            if (quotes && quotes.length > 0) {
                const acceptedQuote = quotes.find(q => q.status === 'accepted') || quotes[0];
                const incoterm = acceptedQuote.incoterm || '---';
                document.getElementById('incoterm_val').textContent = incoterm;
                const summaryIncoterm = document.getElementById('summaryIncoterm');
                if (summaryIncoterm) summaryIncoterm.textContent = incoterm;
            }
        }

        if (clientRes.ok) {
            const data = await clientRes.json();
            if (data.error) {
                console.warn('Client data warning:', data.error);
                document.getElementById('customer_info').textContent = 'Not Found';
                document.getElementById('shipper_info').textContent = 'Not Found';
            } else {
                clientData = data;
                const origin = data.origin;
                const master = data.master;

                creditPeriod = master.credit_period || 0;
                customerInvoicingType = normalizeCustomerInvoicingType(
                    master.customer_invoicing_type
                );

                const currencySelect = document.getElementById('invoice_currency_mode');
                if (currencySelect && presetCurrencyMode && ['usd', 'inr'].includes(presetCurrencyMode)) {
                    currencySelect.value = presetCurrencyMode;
                }
                syncInvoiceCurrencyModeVisibility();

                // Customer Name, Adrs & GST (Origin)
                // Use clean company name (strip branch suffix) on invoice
                const invoiceCustomerName = stripBranchSuffix(origin.unique_client_name || master.client_name);
                const summaryCustomer = document.getElementById('summaryCustomer');
                if (summaryCustomer) summaryCustomer.textContent = invoiceCustomerName || '—';
                const customerAddress = [origin.office_address, origin.office_location]
                    .filter(Boolean)
                    .join(', ');
                document.getElementById('customer_info').innerHTML = renderPartyAddressHtml(
                    invoiceCustomerName,
                    customerAddress,
                    origin.gst_no
                );

                // Shipper Name & Adrs (Master branch — keeps the specific branch name)
                const shipperAddress = [master.office_address, master.office_location]
                    .filter(Boolean)
                    .join(', ');
                document.getElementById('shipper_info').innerHTML = renderPartyAddressHtml(
                    master.client_name,
                    shipperAddress
                );

                document.getElementById('customer_code_val').textContent = master.client_code;

                calculateDueDate();
            }
        } else {
            document.getElementById('customer_info').textContent = 'Could not load client (check login and API).';
            document.getElementById('shipper_info').textContent = '—';
        }

        await loadAdditionalInvoiceDocs(presetAdditionalDocId);
        await refreshInvoiceDetailsForSelection();
    } catch (error) {
        console.error('Error fetching data:', error);
        const cust = document.getElementById('customer_info');
        const ship = document.getElementById('shipper_info');
        if (cust?.textContent?.includes('Loading')) cust.textContent = 'Failed to load — see browser console.';
        if (ship?.textContent?.includes('Loading')) ship.textContent = '—';
        if (typeof showModal === 'function') {
            showModal('Could not load invoice data', 'Refresh the page. If this continues, confirm the API is running.', 'error');
        }
    }
}

function getSelectedItemType() {
    return (document.getElementById('invoice_item_type')?.value || 'all').trim();
}

function getSelectedAdditionalDocId() {
    const raw = (document.getElementById('additional_invoice_doc_id')?.value || '').trim();
    const n = parseInt(raw, 10);
    return Number.isFinite(n) ? n : null;
}

async function loadAdditionalInvoiceDocs(presetAdditionalDocId = '') {
    const row = document.getElementById('additionalInvoiceRefRow');
    const select = document.getElementById('additional_invoice_doc_id');
    if (!row || !select) return;

    try {
        const res = await fetch(`${CONFIG.API_URL}/api/tracking/additional-invoices/${enquiryId}`);
        additionalDocs = res.ok ? await res.json() : [];
    } catch (e) {
        additionalDocs = [];
    }

    // populate dropdown
    const opts = ['<option value="">Select uploaded additional invoice…</option>'];
    for (const d of (additionalDocs || [])) {
        const meta = d.metadata_info || {};
        const chargeLines = Array.isArray(meta.charges) && meta.charges.length
            ? meta.charges
            : (meta.charge_details || meta.amount != null
                ? [{ charge_details: meta.charge_details, amount: meta.amount, currency: meta.currency, roe: meta.roe }]
                : []);
        const curr = (meta.currency || chargeLines[0]?.currency || 'INR').toUpperCase();
        const amt = chargeLines.length
            ? chargeLines.reduce((s, c) => s + (Number(c.amount) || 0), 0)
            : (meta.amount != null && meta.amount !== '' ? Number(meta.amount) : null);
        const roe = meta.roe != null && meta.roe !== '' ? Number(meta.roe) : null;
        const amtPart = Number.isFinite(amt)
            ? ` · ${curr} ${amt.toLocaleString(undefined, { maximumFractionDigits: 2 })}`
            : '';
        const roePart = Number.isFinite(roe) && roe > 1 ? ` · ROE ${roe}` : '';
        const desc = chargeLines.map((c) => c.charge_details).filter(Boolean).join(' + ')
            || meta.charge_details
            || '';
        const descPart = desc ? ` · ${desc}` : '';
        const label = `Doc #${d.id}${descPart}${amtPart}${roePart} • ${d.created_at ? new Date(d.created_at).toLocaleString() : ''}`;
        opts.push(`<option value="${String(d.id)}">${label}</option>`);
    }
    select.innerHTML = opts.join('');

    if (presetAdditionalDocId) {
        select.value = presetAdditionalDocId;
    }

    select.addEventListener('change', async function () {
        await refreshInvoiceDetailsForSelection();
    });

    // show/hide based on current type
    row.style.display = getSelectedItemType() === 'additional' ? '' : 'none';
}

async function refreshInvoiceDetailsForSelection() {
    const itemType = getSelectedItemType();
    const addRow = document.getElementById('additionalInvoiceRefRow');
    if (addRow) addRow.style.display = itemType === 'additional' ? '' : 'none';

    const params = new URLSearchParams({ item_type: itemType });
    if (itemType === 'additional') {
        const docId = getSelectedAdditionalDocId();
        if (docId) params.set('additional_doc_id', String(docId));
    } else {
        const cm = getSelectedCurrencyMode();
        if (cm) params.set('currency_mode', cm);
    }

    // New additional invoice (no doc selected yet): never reuse main invoice number/IRN.
    if (itemType === 'additional' && !params.get('additional_doc_id')) {
        await prepareNewAdditionalInvoiceForm();
        await fetchInvoiceRatesPreview();
        return;
    }

    let invData = null;
    try {
        const invoiceRes = await fetch(`${CONFIG.API_URL}/api/invoice/details/${enquiryId}?${params.toString()}`);
        if (invoiceRes.ok) invData = await invoiceRes.json();
    } catch (e) {
        invData = null;
    }

    // Guard: never treat a main invoice payload as an additional invoice draft.
    if (
        itemType === 'additional' &&
        invData &&
        String(invData.item_type || '').toLowerCase() !== 'additional'
    ) {
        invData = null;
    }

    hasSavedInvoice = !!invData;

    const invInput = document.getElementById('invoice_number');
    if (invInput) invInput.readOnly = false;

    if (invData) {
        if (invInput) invInput.readOnly = true;
        if (invData.customer_invoice_no && !getCustomerInvoiceNo()) {
            syncCustomerInvoiceFromShipper(invData.customer_invoice_no);
        }
        if (invData.place_of_supply) document.getElementById('place_of_supply').value = invData.place_of_supply;
        if (invData.invoice_date) document.getElementById('invoice_date').value = invData.invoice_date;
        if (invData.payment_due_date) document.getElementById('payment_due_date').value = invData.payment_due_date;
        if (invData.irn) document.getElementById('irn_val').value = invData.irn;
        else clearIrnField();
        applyZohoFieldsFromInvoice(invData);
        const roeInput = document.getElementById('invoice_usd_roe');
        if (roeInput) {
            const savedRoe = invData.usd_roe != null ? Number(invData.usd_roe) : NaN;
            if (Number.isFinite(savedRoe) && savedRoe > 0) {
                roeInput.value = String(Math.round(savedRoe * 100) / 100);
            }
        }
    } else {
        // No saved invoice for this selection.
        clearZohoFields();
        if (itemType === 'additional') {
            await prepareNewAdditionalInvoiceForm();
        } else {
            clearIrnField();
            clearInvoiceNumberFields();
        }
    }

    updateInvoiceStatusPill();
    await fetchInvoiceRatesPreview();
}

async function fetchInvoiceRatesPreview() {
    const loading = document.getElementById('zohoPreviewLoading');
    if (loading) loading.hidden = false;
    try {
        const params = buildRatesPreviewParams();
        const res = await fetch(
            `${CONFIG.API_URL}/api/invoice/rates-preview/${enquiryId}?${params.toString()}`
        );
        if (!res.ok) {
            let detail = 'Could not load line items.';
            try {
                const errBody = await res.json();
                if (errBody?.detail) {
                    detail = typeof errBody.detail === 'string'
                        ? errBody.detail
                        : JSON.stringify(errBody.detail);
                }
            } catch (_) { /* ignore */ }
            applyInvoiceRatesPreview(null);
            renderZohoBookingPreview({ error: detail });
            return;
        }
        const data = await res.json();
        applyInvoiceRatesPreview(data);
        renderZohoBookingPreview(data);
    } catch (err) {
        console.warn('Invoice rates preview failed:', err);
        applyInvoiceRatesPreview(null);
        renderZohoBookingPreview({ error: 'Network error while loading line items.' });
    } finally {
        if (loading) loading.hidden = true;
    }
}

function applyInvoiceRatesPreview(data) {
    const banner = document.getElementById('invoiceRatesSourceBanner');
    if (!data) {
        if (banner) banner.hidden = true;
        return;
    }

    const count = (data.lines || []).length;
    if (banner) {
        const dualNote = isDualInvoicingClient()
            ? ` Dual-invoice client: includes only <strong>${(getSelectedCurrencyMode() || 'inr').toUpperCase()}</strong> charge lines from the quote.`
            : '';
        const isUsdInvoice = isDualInvoicingClient() && getSelectedCurrencyMode() === 'usd';
        const roeNote = isUsdInvoice
            ? ' Enter <strong>USD ROE</strong> below — it is saved with the invoice and reused on tax PDF (not live API). Amounts stay in USD (no ROE multiply).'
            : ' Exchange rates come from each line’s Client Ex. Rate on the quote.';
        if (data.source === 'final' && count > 0) {
            banner.hidden = false;
            banner.innerHTML =
                '<i class="fas fa-info-circle" aria-hidden="true"></i> ' +
                `Using <strong>post-SI final quote</strong> client rates (${count} billable charge${count === 1 ? '' : 's'}).` +
                roeNote +
                dualNote;
        } else if (count > 0) {
            banner.hidden = false;
            banner.innerHTML =
                '<i class="fas fa-info-circle" aria-hidden="true"></i> ' +
                `Using <strong>accepted quote</strong> client rates (${count} billable charge${count === 1 ? '' : 's'}).` +
                roeNote +
                dualNote;
        } else if (data.roe_required) {
            banner.hidden = false;
            banner.innerHTML =
                '<i class="fas fa-info-circle" aria-hidden="true"></i> ' +
                'USD invoice: enter <strong>USD ROE</strong> to calculate charge lines for Zoho and the tax PDF.';
        } else {
            banner.hidden = true;
        }
    }
}

function calculateDueDate() {
    const invDateStr = document.getElementById('invoice_date').value;
    if (!invDateStr) return;

    const invDate = new Date(invDateStr);
    invDate.setDate(invDate.getDate() + creditPeriod);

    document.getElementById('payment_due_date').value = invDate.toISOString().split('T')[0];
}

async function generateInvoice(type = 'draft') {
    const invoiceNumber = type === 'proforma'
        ? 'PROFORMA'
        : (effectiveInvoiceNumber() || (type === 'draft' ? 'DRAFT' : ''));
    const invoiceData = {
        enquiry_id: enquiryId,
        place_of_supply: document.getElementById('place_of_supply').value,
        invoice_number: invoiceNumber,
        irn: document.getElementById('irn_val').value,
        invoice_date: document.getElementById('invoice_date').value,
        payment_due_date: document.getElementById('payment_due_date').value
    };

    if (!invoiceData.invoice_number) {
        if (typeof showModal === 'function') {
            showModal(
                'Book in Zoho first',
                'Tax invoice PDF needs the Zoho invoice number. Save the invoice and book it in Zoho, or use Draft PDF before booking.',
                'warning'
            );
        } else {
            alert('Book the invoice in Zoho to get an invoice number for the tax PDF.');
        }
        return;
    }

    const roeLabel = type === 'tax'
        ? 'generate the tax invoice'
        : (type === 'proforma' ? 'generate the proforma' : 'generate the draft');
    if (!requireManualUsdRoe(roeLabel)) {
        return;
    }

    try {
        // Generate and download the invoice PDF
        console.log('Generating invoice with data:', invoiceData);

        // Construct URL with query parameters
        const irnValue = document.getElementById('irn_val').value.trim();
        const customerInvNo = getCustomerInvoiceNo();
        const params = new URLSearchParams({
            invoice_number: invoiceData.invoice_number,
            place_of_supply: invoiceData.place_of_supply,
            invoice_date: invoiceData.invoice_date,
            invoice_type: type,           // 'draft', 'tax', or 'proforma'
            item_type: document.getElementById('invoice_item_type').value || 'all'
        });
        if (type === 'proforma') {
            const blFields = {
                consignee: 'consignee_val',
                port_of_origin: 'origin_val',
                final_destination: 'dest_val',
                vessel: 'vessel_val',
                voyage: 'voyage_val',
                etd: 'etd_val',
                eta: 'eta_val',
                master_number: 'master_no_val',
            };
            Object.entries(blFields).forEach(([param, id]) => {
                const el = document.getElementById(id);
                const val = el
                    ? ((el.tagName === 'INPUT' ? el.value : el.textContent) || '').trim()
                    : '';
                if (val && val !== '---' && val !== '-') params.append(param, val);
            });
        }
        const pdfCurrencyMode = getSelectedCurrencyMode();
        if (pdfCurrencyMode) params.append('currency_mode', pdfCurrencyMode);
        const manualUsdRoe = getManualUsdRoe();
        if (pdfCurrencyMode === 'usd' && manualUsdRoe != null) {
            params.append('usd_roe', String(manualUsdRoe));
        }
        if (customerInvNo) params.append('customer_invoice_no', customerInvNo);
        if (irnValue) params.append('irn', irnValue);
        const addDocId = getSelectedAdditionalDocId();
        if ((params.get('item_type') || '') === 'additional' && addDocId) {
            params.append('additional_doc_id', String(addDocId));
        }
        const pdfUrl = `${CONFIG.API_URL}/api/invoice/generate/${enquiryId}?${params.toString()}`;
        window.open(pdfUrl, '_blank');

        if (typeof showModal === 'function') {
            showModal('Success', type === 'proforma' ? 'Proforma invoice generated.' : 'Invoice generated successfully!', 'success');
        } else {
            alert(type === 'proforma' ? 'Proforma invoice generated.' : 'Invoice generated successfully!');
        }
    } catch (error) {
        console.error('Error generating invoice:', error);
        if (typeof showModal === 'function') {
            showModal('Error', 'Failed to generate invoice', 'error');
        } else {
            alert('Failed to generate invoice');
        }
    }
}

function handleLogout() {
    localStorage.removeItem('user');
    window.location.href = '/login';
}

function togglePdfDropdown() {
    const menu = document.getElementById('pdfDropdownMenu');
    if (menu) menu.style.display = menu.style.display === 'none' ? 'block' : 'none';
}

// Close dropdown when clicking outside
document.addEventListener('click', function (e) {
    const wrap = document.getElementById('pdfDropdownWrap');
    const menu = document.getElementById('pdfDropdownMenu');
    if (wrap && menu && !wrap.contains(e.target)) {
        menu.style.display = 'none';
    }
});

function confirmRecordInvoice() {
    // Check if Enquiry ID is present
    if (!enquiryId) {
        if (typeof showModal === 'function') showModal('Error', 'Enquiry ID is missing.', 'error');
        else alert('Enquiry ID is missing.');
        return;
    }

    if (hasSavedInvoice) {
        if (typeof showModal === 'function') {
            showModal('Already Recorded', 'This invoice has already been saved to the system.', 'info');
        } else {
            alert('This invoice has already been saved to the system.');
        }
        return;
    }

    // Use showModal with confirmation callback
    if (typeof showModal === 'function') {
        showModal(
            'Confirm Recording',
            'Save this invoice in Atlas? The <b>invoice number</b> will be taken from <b>Zoho Books</b> when you book it there.',
            'info',
            function () {
                recordInvoice();
            }
        );
    } else {
        if (confirm('Save this invoice? The invoice number will come from Zoho when you book it there.')) {
            recordInvoice();
        }
    }
}

async function recordInvoice() {
    clearInvoiceNumberFields();
    const zohoNoEl = document.getElementById('zoho_invoice_number');
    if (zohoNoEl) zohoNoEl.value = '';

    const customerInvNo = getCustomerInvoiceNo();
    const itemType = getSelectedItemType();
    const additionalDocId = itemType === 'additional' ? getSelectedAdditionalDocId() : null;
    const currencyMode = getSelectedCurrencyMode();
    if (!requireManualUsdRoe('record the invoice')) {
        return;
    }
    const invoiceData = {
        enquiry_id: parseInt(enquiryId),
        place_of_supply: document.getElementById('place_of_supply').value,
        customer_invoice_no: customerInvNo || null,
        irn: document.getElementById('irn_val').value || null,
        invoice_date: document.getElementById('invoice_date').value,
        payment_due_date: document.getElementById('payment_due_date').value,
        item_type: itemType || 'all',
        currency_mode: currencyMode,
        usd_roe: currencyMode === 'usd' ? getManualUsdRoe() : null,
        additional_doc_id: additionalDocId,
        remark: itemType === 'additional'
            ? 'Additional invoice'
            : (currencyMode === 'usd'
                ? 'USD invoice (USD charge lines only)'
                : (currencyMode === 'inr' && isDualInvoicingClient()
                    ? 'INR invoice (INR charge lines only)'
                    : 'Main invoice')),
        zoho_invoice_date: (document.getElementById('zoho_invoice_date')?.value || '').trim() || null,
    };

    // Ensure dates are valid
    if (!invoiceData.invoice_date) {
        if (typeof showModal === 'function') showModal('Validation Error', 'Please select Invoice Date', 'warning');
        else alert('Please select Invoice Date');
        return;
    }

    if (invoiceData.item_type === 'additional' && !invoiceData.additional_doc_id) {
        if (typeof showModal === 'function') showModal('Validation Error', 'Please select Additional Invoice Ref', 'warning');
        else alert('Please select Additional Invoice Ref');
        return;
    }

    // Default due date if empty
    if (!invoiceData.payment_due_date) {
        invoiceData.payment_due_date = invoiceData.invoice_date;
    }

    try {
        const response = await fetch(`${CONFIG.API_URL}/api/invoice/record`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(invoiceData)
        });

        const data = await response.json();

        if (response.ok) {
            hasSavedInvoice = true;
            if (data.id) recordedInvoiceId = data.id;
            lastZohoSyncStatus = data.zoho_sync_status || (data.zoho_book_queued ? 'pending' : null);
            lastZohoSyncError = null;
            updateInvoiceStatusPill();
            renderZohoArSyncPanel({
                id: data.id,
                zoho_sync_status: lastZohoSyncStatus,
            });
            if (data.zoho_book_queued) {
                [2, 5, 10, 20, 35].forEach((sec) => {
                    setTimeout(() => refreshInvoiceDetailsForSelection(), sec * 1000);
                });
            }
            setInvoiceNumberDisplay(data.invoice_number, {
                pendingZoho: !!data.invoice_number_pending_zoho,
            });
            const hasIrn = !!(invoiceData.irn && String(invoiceData.irn).trim());
            const zohoDone = String(lastZohoSyncStatus || '').toLowerCase() === 'synced';
            const hasInvoiceNo = !!(data.invoice_number && String(data.invoice_number).trim() && !data.invoice_number_pending_zoho);
            const awaitingZoho = !!(data.zoho_book_queued || data.invoice_number_pending_zoho);
            if (typeof notifyFinanceParentRefresh === 'function') {
                notifyFinanceParentRefresh({
                    close: !awaitingZoho,
                    section: 'invoices',
                    moveToCompleted: hasIrn && hasInvoiceNo && zohoDone,
                });
            }
            const savedNo = data.invoice_number ? ` (${data.invoice_number})` : '';
            const zohoNote = awaitingZoho
                ? '<br><small>Booking in Zoho Books… If it fails, use <strong>Retry Zoho</strong> here — the invoice stays in Atlas until Zoho succeeds.</small>'
                : '';
            if (typeof showModal === 'function') {
                showModal('Saved in Atlas', `Invoice recorded${savedNo}.${zohoNote}`, 'success');
            } else {
                alert(`Invoice recorded successfully${savedNo}!`);
            }
        } else {
            const errorMsg = data.detail || 'Failed to record invoice';
            if (typeof showModal === 'function') {
                showModal('Error', errorMsg, 'error');
            } else {
                alert('Error: ' + errorMsg);
            }
        }
    } catch (error) {
        console.error('Error recording invoice:', error);
        if (typeof showModal === 'function') {
            showModal('Error', 'Network error or server unreachable', 'error');
        } else {
            alert('Error: Network error or server unreachable');
        }
    }
}
