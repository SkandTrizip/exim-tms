// ==========================================
// Upload & Track Page - JavaScript
// ==========================================

let currentEnquiryData = null;
let currentPricingData = null;
let currentFinalQuoteData = null;
let uploadedFiles = {};
let trackingQuoteConfirmed = false;
/** When true, freight is cancelled — additional invoice upload is still allowed. */
let trackingBookingCancelled = false;
let editingAdditionalDocId = null;
let additionalInvoiceIrnByDocId = {};

function syncPricingDataToWindow(quote) {
    currentPricingData = quote;
    window.currentPricingData = quote;
}

window.currentPricingData = null;

function isAcceptedQuoteRecord(q) {
    return String(q?.status || '').toLowerCase() === 'accepted';
}

function setTrackingBlockedUntilConfirm(blocked) {
    trackingQuoteConfirmed = !blocked;
    let banner = document.getElementById('trackingConfirmRequired');
    if (blocked) {
        if (!banner) {
            banner = document.createElement('div');
            banner.id = 'trackingConfirmRequired';
            banner.setAttribute('role', 'status');
            banner.style.cssText = 'margin-bottom:16px;padding:14px 16px;border-radius:8px;background:#fef3c7;color:#92400e;font-weight:600;';
            const host = document.querySelector('.upload-track-container') || document.getElementById('mainContent');
            if (host) host.prepend(banner);
        }
        banner.textContent = 'Confirm the quote first. Tracking is available only after the quote is locked.';
        const saveBtn = document.querySelector('#saveTrackingBtn, button[onclick="saveTracking()"]');
        if (saveBtn) {
            saveBtn.disabled = true;
            saveBtn.setAttribute('aria-disabled', 'true');
        }
    } else if (banner) {
        banner.remove();
    }
}

// ==========================================
// Initialization
// ==========================================
document.addEventListener('DOMContentLoaded', async function () {
    if (new URLSearchParams(window.location.search).get('embedded') === '1') {
        document.documentElement.classList.add('embedded-mode');
        document.body.classList.add('embedded-mode');
    }
    console.log('📦 Upload & Track page loaded');
    await loadEnquiryData();
    // Run after enquiry + documents load so BL View link and checklist stay in sync
    await loadChecklistState();
    hideEmbeddedDrawerBackButtons();

    // Attach autosave to metadata fields
    const metadataFields = [
        'si_number', 'bl_consignee', 'bl_port_origin', 'bl_final_dest', 'bl_master_number',
        'bl_vessel', 'bl_voyage', 'bl_etd', 'bl_eta', 'bl_container_number'
    ];
    metadataFields.forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            el.addEventListener('change', saveChecklistState);
            el.addEventListener('input', saveChecklistState);
        }
    });
});

/**
 * Load enquiry and pricing data from URL parameters or localStorage
 */
async function loadEnquiryData() {
    // Try to get enquiry ID from URL parameters
    const urlParams = new URLSearchParams(window.location.search);
    const enquiryId = urlParams.get('enquiry_id');

    if (enquiryId) {
        await fetchEnquiryById(enquiryId);
    } else {
        // Try to load from localStorage as fallback
        const storedEnquiry = localStorage.getItem('currentEnquiry');
        const storedPricing = localStorage.getItem('currentPricing');

        if (storedEnquiry) {
            currentEnquiryData = JSON.parse(storedEnquiry);
            populateShipmentInfo();
        }

        if (storedPricing) {
            syncPricingDataToWindow(JSON.parse(storedPricing));
            populateInvoiceInfo();
        }

        if (!storedEnquiry && !storedPricing) {
            console.warn('⚠️ No enquiry data found. Please complete previous stages first.');
        }
    }
}

/**
 * Fetch enquiry data from backend by ID
 */
async function fetchEnquiryById(enquiryId) {
    try {
        const response = await fetch(`${CONFIG.API_URL}/api/enquiry/${enquiryId}`);
        if (response.ok) {
            currentEnquiryData = await response.json();
            populateShipmentInfo();

            // Fetch associated pricing data
            await fetchPricingData(enquiryId);
            await fetchFinalQuoteData();

            // Fetch associated documents
            await fetchUploadedDocuments(enquiryId);

            // Fetch associated payments
            await fetchAdditionalPayments(enquiryId);
        } else {
            console.warn('Enquiry not found in database, trying localStorage...');
            // Fall back to localStorage
            const storedEnquiry = localStorage.getItem('currentEnquiry');
            const storedPricing = localStorage.getItem('currentPricing');

            if (storedEnquiry) {
                currentEnquiryData = JSON.parse(storedEnquiry);
                populateShipmentInfo();
            }

            if (storedPricing) {
                syncPricingDataToWindow(JSON.parse(storedPricing));
                populateInvoiceInfo();
            }

            if (!storedEnquiry && !storedPricing) {
                console.error('Failed to fetch enquiry data and no localStorage data available');
                showModal('Error', 'Could not load enquiry data. Please try again.', 'error');
            }
        }
    } catch (error) {
        console.error('Error fetching enquiry:', error);
        // Try localStorage as fallback
        const storedEnquiry = localStorage.getItem('currentEnquiry');
        const storedPricing = localStorage.getItem('currentPricing');

        if (storedEnquiry) {
            currentEnquiryData = JSON.parse(storedEnquiry);
            populateShipmentInfo();
        }

        if (storedPricing) {
            syncPricingDataToWindow(JSON.parse(storedPricing));
            populateInvoiceInfo();
        }

        if (!storedEnquiry && !storedPricing) {
            showModal('Response Error', 'Error connecting to server. Please ensure the backend is running.', 'error');
        }
    }
}

/**
 * Fetch pricing data for the enquiry
 */
async function fetchPricingData(enquiryId) {
    try {
        const response = await fetch(`${CONFIG.API_URL}/api/quotes/enquiry/${enquiryId}`);
        if (response.ok) {
            const pricingList = await response.json();
            if (pricingList && pricingList.length > 0) {
                const acceptedQuote = pricingList.find(isAcceptedQuoteRecord);
                if (!acceptedQuote) {
                    setTrackingBlockedUntilConfirm(true);
                    return;
                }
                setTrackingBlockedUntilConfirm(false);
                syncPricingDataToWindow(acceptedQuote);
                populateInvoiceInfo();
                updateUpdateQuoteRowVisibility();
            } else {
                setTrackingBlockedUntilConfirm(true);
            }
        } else {
            console.warn('No pricing data found for this enquiry');
            setTrackingBlockedUntilConfirm(true);
        }
    } catch (error) {
        console.error('Error fetching pricing data:', error);
        setTrackingBlockedUntilConfirm(true);
    }
}

/**
 * Map API document_type / aliases → DOM element id suffix (…FileName), incl. BL → blFileName.
 */
function getTrackingDocDisplayId(documentType) {
    const raw = (documentType || '').toString().trim();
    if (!raw) return 'unknownFileName';
    const norm = raw.toLowerCase().replace(/[\s_-]/g, '');
    const byNorm = {
        bol: 'blFileName',
        billoflading: 'blFileName',
        housebilloflading: 'blFileName',
        masterbilloflading: 'blFileName',
        bl: 'blFileName',
        blreceived: 'blFileName',
        mbl: 'blFileName',
        hbl: 'blFileName',
        shippinginvoice: 'shippingInvoiceFileName',
        clientconfirm: 'clientConfirmFileName',
        booking: 'bookingFileName',
        draftsi: 'draftSiFileName',
        si: 'siFileName',
        shippingbill: 'shippingBillFileName',
        origincert: 'originCertFileName',
        customsdeclaration: 'customsDeclarationFileName',
        insurancecert: 'insuranceCertFileName',
        commercialinvoice: 'commercialInvoiceFileName',
        packinglist: 'packingListFileName'
    };
    if (byNorm[norm]) return byNorm[norm];
    // e.g. bl_received, BL_copy → normalize underscores away above; catch remaining *bl* doc labels
    if (norm.includes('billoflading') || norm === 'masterbl' || norm === 'housebl') {
        return 'blFileName';
    }
    return `${raw}FileName`;
}

function setBlReceivedViewLink(fileUrl) {
    const link = document.getElementById('link_view_bl_received');
    if (!link || !fileUrl) return;
    link.href = fileUrl;
    link.style.display = 'inline-flex';
}

function hideBlReceivedViewLink() {
    const link = document.getElementById('link_view_bl_received');
    if (!link) return;
    link.style.display = 'none';
    link.removeAttribute('href');
}

/**
 * Fetch and display already uploaded documents
 */
async function loadAdditionalInvoiceIrnMap(enquiryId) {
    additionalInvoiceIrnByDocId = {};
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/invoice/list`);
        if (!res.ok) return;
        const list = await res.json();
        if (!Array.isArray(list)) return;
        for (const inv of list) {
            if (inv.enquiry_id !== enquiryId) continue;
            if (String(inv.item_type || '').toLowerCase() !== 'additional') continue;
            if (inv.additional_doc_id == null) continue;
            const irn = (inv.irn || '').trim();
            additionalInvoiceIrnByDocId[String(inv.additional_doc_id)] = !!irn;
        }
    } catch (e) {
        console.warn('Could not load invoice IRN map', e);
    }
}

function canEditAdditionalInvoiceDoc(docId) {
    return !additionalInvoiceIrnByDocId[String(docId)];
}

function additionalInvoiceQuoteRoe() {
    const containers = (currentFinalQuoteData?.containers?.length
        ? currentFinalQuoteData.containers
        : currentPricingData?.containers) || [];
    if (typeof findOceanFreightRoes !== 'function') return null;
    const roes = findOceanFreightRoes(containers);
    const client = Number(roes?.clientRoe);
    const line = Number(roes?.lineRoe);
    if (Number.isFinite(client) && client > 1) return client;
    if (Number.isFinite(line) && line > 1) return line;
    return null;
}

function additionalInvoiceChargeLines(meta) {
    const rows = Array.isArray(meta?.charges) ? meta.charges : null;
    if (rows && rows.length) {
        return rows.map((r) => ({
            charge_details: r.charge_details || '',
            hsn_sac: r.hsn_sac || '',
            amount: r.amount,
            currency: r.currency || meta.currency,
            roe: r.roe != null ? r.roe : meta.roe,
        }));
    }
    if (meta && (meta.charge_details || meta.amount != null)) {
        return [{
            charge_details: meta.charge_details || '',
            hsn_sac: meta.hsn_sac || '',
            amount: meta.amount,
            currency: meta.currency,
            roe: meta.roe,
        }];
    }
    return [];
}

function syncAdditionalInvoiceChargeRowButtons() {
    const wrap = document.getElementById('add_inv_charge_rows');
    if (!wrap) return;
    const rows = wrap.querySelectorAll('.add-inv-charge-row');
    rows.forEach((row) => {
        const btn = row.querySelector('[data-remove-charge]');
        if (btn) btn.style.visibility = rows.length > 1 ? 'visible' : 'hidden';
    });
}

function addAdditionalInvoiceChargeRow(preset) {
    const wrap = document.getElementById('add_inv_charge_rows');
    if (!wrap) return;
    const row = document.createElement('div');
    row.className = 'add-inv-charge-row';
    row.style.cssText = 'display:grid;grid-template-columns:minmax(140px,2fr) minmax(90px,0.9fr) minmax(90px,0.9fr) 36px;gap:8px;align-items:end;';
    const desc = (preset && preset.charge_details) || '';
    const hsn = (preset && preset.hsn_sac) || '';
    const amt = preset && preset.amount != null ? preset.amount : '';
    row.innerHTML = `
        <div class="form-group" style="margin-bottom:0;">
            <label style="font-size:11px;color:#64748b;margin-bottom:4px;display:block;">Charge details</label>
            <input type="text" class="form-control add-inv-desc" placeholder="e.g. Demurrage" value="${String(desc).replace(/"/g, '&quot;')}"
                style="padding:6px 10px;font-size:12px;">
        </div>
        <div class="form-group" style="margin-bottom:0;">
            <label style="font-size:11px;color:#64748b;margin-bottom:4px;display:block;">HSN/SAC</label>
            <input type="text" class="form-control add-inv-hsn" placeholder="996511" value="${String(hsn).replace(/"/g, '&quot;')}"
                style="padding:6px 10px;font-size:12px;">
        </div>
        <div class="form-group" style="margin-bottom:0;">
            <label style="font-size:11px;color:#64748b;margin-bottom:4px;display:block;">Amount</label>
            <input type="number" class="form-control add-inv-amount" placeholder="Amount" step="0.01" value="${amt === '' ? '' : amt}"
                style="padding:6px 10px;font-size:12px;">
        </div>
        <button type="button" class="btn btn-outline" data-remove-charge title="Remove charge"
            style="padding:6px 8px;font-size:12px;color:#dc2626;border-color:#fecaca;">
            <i class="fas fa-times"></i>
        </button>
    `;
    const descInput = row.querySelector('.add-inv-desc');
    const hsnInput = row.querySelector('.add-inv-hsn');
    descInput?.addEventListener('blur', () => {
        if (hsnInput && !hsnInput.value.trim() && typeof resolveHsnSac === 'function') {
            hsnInput.value = resolveHsnSac(descInput.value, '') || '';
        }
    });
    row.querySelector('.add-inv-amount')?.addEventListener('input', updateAdditionalInvoiceInrHint);
    row.querySelector('[data-remove-charge]')?.addEventListener('click', () => {
        const wrapEl = document.getElementById('add_inv_charge_rows');
        if (wrapEl && wrapEl.querySelectorAll('.add-inv-charge-row').length <= 1) return;
        row.remove();
        syncAdditionalInvoiceChargeRowButtons();
        updateAdditionalInvoiceInrHint();
    });
    wrap.appendChild(row);
    syncAdditionalInvoiceChargeRowButtons();
    updateAdditionalInvoiceInrHint();
}

function resetAdditionalInvoiceChargeRows(presets) {
    const wrap = document.getElementById('add_inv_charge_rows');
    if (!wrap) return;
    wrap.innerHTML = '';
    const rows = (presets && presets.length) ? presets : [{}];
    rows.forEach((p) => addAdditionalInvoiceChargeRow(p));
}

function collectAdditionalInvoiceCharges() {
    const wrap = document.getElementById('add_inv_charge_rows');
    const rows = wrap ? Array.from(wrap.querySelectorAll('.add-inv-charge-row')) : [];
    return rows.map((row) => ({
        charge_details: (row.querySelector('.add-inv-desc')?.value || '').trim(),
        hsn_sac: (row.querySelector('.add-inv-hsn')?.value || '').trim(),
        amount: row.querySelector('.add-inv-amount')?.value,
    }));
}

function updateAdditionalInvoiceInrHint() {
    const hint = document.getElementById('add_inv_inr_hint');
    if (!hint) return;
    const curr = (document.getElementById('add_inv_currency')?.value || 'INR').toUpperCase();
    let roe = parseFloat(document.getElementById('add_inv_roe')?.value);
    if (curr !== 'INR' && (!Number.isFinite(roe) || roe <= 0 || roe === 1)) {
        const quoteRoe = additionalInvoiceQuoteRoe();
        if (quoteRoe) roe = quoteRoe;
    }
    const charges = collectAdditionalInvoiceCharges();
    let totalFx = 0;
    charges.forEach((c) => {
        const amt = parseFloat(c.amount);
        if (Number.isFinite(amt) && amt > 0) totalFx += amt;
    });
    if (!(totalFx > 0)) {
        hint.textContent = '';
        return;
    }
    if (curr === 'INR') {
        hint.textContent = `₹${Math.round(totalFx).toLocaleString()}`;
        return;
    }
    if (!Number.isFinite(roe) || roe <= 0) {
        hint.textContent = `${curr} ${totalFx.toLocaleString(undefined, { maximumFractionDigits: 2 })} · enter ROE`;
        return;
    }
    hint.textContent = `≈ ₹${Math.round(totalFx * roe).toLocaleString()}  (${curr} ${totalFx.toLocaleString(undefined, { maximumFractionDigits: 2 })} × ${roe})`;
}

window.addAdditionalInvoiceChargeRow = addAdditionalInvoiceChargeRow;
window.updateAdditionalInvoiceInrHint = updateAdditionalInvoiceInrHint;

function clearAdditionalInvoiceEditMode() {
    editingAdditionalDocId = null;
    const saveBtn = document.querySelector('#details_additional_invoice .btn-primary');
    if (saveBtn) saveBtn.textContent = 'Save';
}

function startEditAdditionalInvoice(doc) {
    if (!doc || !canEditAdditionalInvoiceDoc(doc.id)) return;
    editingAdditionalDocId = doc.id;
    const meta = doc.metadata_info || {};
    const currSelect = document.getElementById('add_inv_currency');
    if (currSelect) currSelect.value = (meta.currency || 'INR').toUpperCase();
    onAdditionalInvoiceCurrencyChange();
    const roeInput = document.getElementById('add_inv_roe');
    const savedRoe = parseFloat(meta.roe);
    if (roeInput && (meta.currency || 'INR').toUpperCase() !== 'INR') {
        if (Number.isFinite(savedRoe) && savedRoe > 1) {
            roeInput.value = String(savedRoe);
        }
    }
    resetAdditionalInvoiceChargeRows(additionalInvoiceChargeLines(meta));
    const nameDiv = document.getElementById('additionalInvoiceFileName');
    if (nameDiv) nameDiv.textContent = doc.file_name || 'Keep existing file or upload a new one';
    showCancelledAdditionalInvoiceForm();
    const saveBtn = document.querySelector('#details_additional_invoice .btn-primary');
    if (saveBtn) saveBtn.textContent = 'Update';
    updateAdditionalInvoiceInrHint();
}

function addChargeToExistingAdditionalInvoice(doc) {
    startEditAdditionalInvoice(doc);
    addAdditionalInvoiceChargeRow();
    const lastDesc = document.querySelector('#add_inv_charge_rows .add-inv-charge-row:last-child .add-inv-desc');
    lastDesc?.focus();
}

window.startEditAdditionalInvoice = startEditAdditionalInvoice;
window.addChargeToExistingAdditionalInvoice = addChargeToExistingAdditionalInvoice;

async function deleteAdditionalInvoiceDoc(doc) {
    if (!doc?.id) return;
    const desc = additionalInvoiceChargeLines(doc.metadata_info || {})
        .map((c) => c.charge_details)
        .filter(Boolean)
        .join(', ') || doc.file_name || 'this additional invoice';
    if (!confirm(`Remove “${desc}”? Add its charges onto the other invoice first if you meant them to be one invoice.`)) {
        return;
    }
    try {
        const token = localStorage.getItem('token') || '';
        const res = await fetch(`${CONFIG.API_URL}/api/tracking/additional-invoice/${doc.id}`, {
            method: 'DELETE',
            headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            showModal('Error', err.detail || 'Could not delete this additional invoice.', 'error');
            return;
        }
        if (editingAdditionalDocId === doc.id) {
            hideCancelledAdditionalInvoiceForm();
        }
        const listEl = document.getElementById('additionalInvoicesList');
        if (listEl) listEl.innerHTML = '';
        await fetchUploadedDocuments(currentEnquiryData.id);
        showModal('Removed', 'Additional invoice deleted. Dashboard economics will refresh from the remaining charges.', 'success');
    } catch (e) {
        console.error(e);
        showModal('Error', 'Could not delete this additional invoice.', 'error');
    }
}

window.deleteAdditionalInvoiceDoc = deleteAdditionalInvoiceDoc;

async function fetchUploadedDocuments(enquiryId) {
    try {
        await loadAdditionalInvoiceIrnMap(enquiryId);
        const response = await fetch(`${CONFIG.API_URL}/api/tracking/enquiry/${enquiryId}`);
        if (response.ok) {
            const documents = await response.json();
            console.log('📎 Existing documents found:', documents);

            hideBlReceivedViewLink();
            const listEl = document.getElementById('additionalInvoicesList');
            if (listEl) listEl.innerHTML = '';

            documents.forEach(doc => {
                const filename = (doc.file_path || '').split(/[/\\]/).pop();
                const fileUrl = `${CONFIG.API_URL}/uploads/${encodeURIComponent(filename)}`;
                const metadata = doc.metadata_info || {};

                // 1. Handling for Additional Invoices
                if (doc.document_type === 'additionalInvoice') {
                    const listEl = document.getElementById('additionalInvoicesList');
                    if (listEl) {
                        let metaHtml = "";
                        const chargeLines = additionalInvoiceChargeLines(metadata);
                        if (chargeLines.length) {
                            const curr = (metadata.currency || chargeLines[0].currency || 'INR').toUpperCase();
                            let roe = parseFloat(metadata.roe != null ? metadata.roe : (chargeLines[0].roe != null ? chargeLines[0].roe : NaN));
                            if (curr !== 'INR' && (!Number.isFinite(roe) || roe <= 0 || roe === 1)) {
                                const quoteRoe = additionalInvoiceQuoteRoe();
                                if (quoteRoe) roe = quoteRoe;
                            }
                            const roeLabel = curr === 'INR'
                                ? '1.00'
                                : (Number.isFinite(roe) && roe > 0 ? Number(roe).toFixed(2) : '—');
                            const lineHtml = chargeLines.map((line) => {
                                const amt = parseFloat(line.amount || 0);
                                const lineCurr = (line.currency || curr).toUpperCase();
                                const amtLabel = lineCurr === 'INR'
                                    ? `₹${amt.toLocaleString()}`
                                    : `${lineCurr} ${amt.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
                                let calcLabel = amtLabel;
                                if (lineCurr !== 'INR' && Number.isFinite(roe) && roe > 1 && amt > 0) {
                                    calcLabel = `${lineCurr} ${amt.toLocaleString(undefined, { maximumFractionDigits: 2 })} × ${Number(roe).toFixed(2)} = ₹${Math.round(amt * roe).toLocaleString()}`;
                                }
                                return `
                                <div style="margin-top: 4px; padding-top: 4px; border-top: 1px dashed #e2e8f0; display: grid; grid-template-columns: 2fr 1fr 1.6fr; gap: 8px; font-size: 10px; color: #64748b;">
                                    <span><strong>Desc:</strong> ${line.charge_details || '-'}</span>
                                    <span><strong>HSN:</strong> ${line.hsn_sac || '-'}</span>
                                    <span style="text-align: right; font-weight: 700; color: var(--navy-800);">${calcLabel}</span>
                                </div>`;
                            }).join('');
                            metaHtml = lineHtml;
                        }

                        const editable = canEditAdditionalInvoiceDoc(doc.id);
                        const item = document.createElement('div');
                        item.innerHTML = `
                            <div style="display: flex; flex-direction: column; gap: 4px; padding: 8px 12px; background: #f8fafc; border-radius: 6px; border: 1px solid var(--border-light);">
                                <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                                    <i class="fas fa-file-invoice" style="color: var(--primary);"></i>
                                    <span style="flex: 1; font-weight: 600; font-size: 11px; min-width: 120px;">${doc.file_name}</span>
                                    <a href="${fileUrl}" target="_blank" rel="noopener noreferrer" style="color: var(--primary); font-size: 11px; font-weight: 600; text-decoration: none;">View</a>
                                    ${editable
                                        ? `<button type="button" class="btn btn-outline" style="padding:4px 10px;font-size:11px;" data-add-charge-additional-id="${doc.id}"><i class="fas fa-plus"></i> Add charge</button>
                                           <button type="button" class="btn btn-outline" style="padding:4px 10px;font-size:11px;" data-edit-additional-id="${doc.id}">Edit</button>
                                           <button type="button" class="btn btn-outline" style="padding:4px 10px;font-size:11px;color:#dc2626;border-color:#fecaca;" data-delete-additional-id="${doc.id}">Delete</button>`
                                        : '<span style="font-size:10px;color:var(--text-tertiary);">IRN recorded</span>'}
                                </div>
                                ${metaHtml}
                            </div>
                        `;
                        listEl.appendChild(item);
                        const addChargeBtn = item.querySelector('[data-add-charge-additional-id]');
                        if (addChargeBtn) {
                            addChargeBtn.addEventListener('click', () => addChargeToExistingAdditionalInvoice(doc));
                        }
                        const editBtn = item.querySelector('[data-edit-additional-id]');
                        if (editBtn) {
                            editBtn.addEventListener('click', () => startEditAdditionalInvoice(doc));
                        }
                        const deleteBtn = item.querySelector('[data-delete-additional-id]');
                        if (deleteBtn) {
                            deleteBtn.addEventListener('click', () => deleteAdditionalInvoiceDoc(doc));
                        }
                        return; // Return for forEach callback (like continue)
                    }
                }

                // 2. Mapping for all other documents (including Main Shipping Invoice)
                const displayId = getTrackingDocDisplayId(doc.document_type);
                const isBlDoc = displayId === 'blFileName';

                const displayElement = document.getElementById(displayId);
                if (displayElement) {
                    displayElement.innerHTML = `
                        <div style="display: flex; align-items: center; gap: 8px; padding: 8px; background: white; border-radius: 4px; border: 1px solid var(--border-light); margin-top: 4px;">
                            <i class="fas fa-check-circle" style="color: var(--success);"></i>
                            <span style="flex: 1; font-weight: 500; font-size: 11px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" title="${doc.file_name}">${doc.file_name}</span>
                            <a href="${fileUrl}" target="_blank" rel="noopener noreferrer" style="color: var(--primary); text-decoration: none; font-size: 11px; font-weight: 600; display: flex; align-items: center; gap: 4px; padding: 2px 4px;">
                                <i class="fas fa-eye"></i> View
                            </a>
                        </div>
                    `;
                }
                if (isBlDoc) {
                    setBlReceivedViewLink(fileUrl);
                }
            });
        }
    } catch (error) {
        console.error('Error fetching documents:', error);
    }
}

// ==========================================
// Display Population Functions
// ==========================================

/**
 * Populate General Shipment Information section
 */
function populateShipmentInfo() {
    if (!currentEnquiryData) {
        console.warn('⚠️ No enquiry data available');
        return;
    }

    const setTextContent = (id, value) => {
        const element = document.getElementById(id);
        if (element) {
            element.textContent = (value !== undefined && value !== null && value !== '') ? value : '-';
        }
    };

    setTextContent('display_enquiry_number', currentEnquiryData.enquiry_number);
    setTextContent('display_client_name', currentEnquiryData.client_name);
    setTextContent('display_shipment_type', currentEnquiryData.shipment_type);
    setTextContent('display_origin', currentEnquiryData.origin);
    setTextContent('display_destination', currentEnquiryData.destination);
    setTextContent('display_commodity', currentEnquiryData.commodity);

    // Container information
    if (currentEnquiryData.container_type) {
        const containerInfo = `${currentEnquiryData.container_count || 1}x ${currentEnquiryData.container_type}`;
        setTextContent('display_container_type', containerInfo);
    }

    console.log('✅ Shipment information populated');
    updateInitialStatus();
    updateGenerateHblRowVisibility();
}

function updateGenerateHblRowVisibility() {
    const row = document.getElementById('row_generate_hbl');
    if (!row) return;
    const siChecked = !!document.getElementById('status_si_submitted')?.checked;
    const hblRequired = !!currentEnquiryData?.hbl_required;
    row.style.display = siChecked && hblRequired ? 'table-row' : 'none';
    if (typeof updateUpdateQuoteRowVisibility === 'function') {
        updateUpdateQuoteRowVisibility();
    }
}

function openGenerateHblFromTracking() {
    if (!currentEnquiryData?.id) {
        showModal('Error', 'Enquiry not loaded. Please refresh the page.', 'error');
        return;
    }
    if (!currentEnquiryData.hbl_required) {
        showModal('HBL Not Required', 'This sale does not have HBL required.', 'info');
        return;
    }
    const siChecked = !!document.getElementById('status_si_submitted')?.checked;
    if (!siChecked) {
        showModal('SI Required', 'Upload SI and mark SI Submitted before generating HBL.', 'warning');
        return;
    }
    const url = `/hbl-document?enquiry_id=${currentEnquiryData.id}`;
    const target = window.parent !== window ? window.parent : window;
    target.location.href = url;
}

/**
 * Fetch final quote (post-SI revisions) for the accepted source quote.
 */
async function fetchFinalQuoteData() {
    if (!currentPricingData?.id || currentPricingData.status !== 'accepted') {
        currentFinalQuoteData = null;
        return;
    }
    try {
        const response = await fetch(`${CONFIG.API_URL}/api/quotes/${currentPricingData.id}/final`);
        if (response.ok) {
            const data = await response.json();
            currentFinalQuoteData = data || null;
        } else {
            currentFinalQuoteData = null;
        }
    } catch (error) {
        console.error('Error fetching final quote:', error);
        currentFinalQuoteData = null;
    }
    refreshQuoteSnapshotDisplays();
}

function refreshQuoteSnapshotDisplays() {
    if (!currentPricingData) return;
    const setInr = (id, amount) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = amount != null ? `₹${amount.toLocaleString()}` : '—';
    };

    const initialInr = currentPricingData.final_quote_inr != null
        ? Math.round(currentPricingData.final_quote_inr)
        : (currentPricingData.total_origin_charges_inr
            ? Math.round(currentPricingData.total_origin_charges_inr)
            : null);

    const containers = (currentFinalQuoteData?.containers?.length
        ? currentFinalQuoteData.containers
        : currentPricingData.containers) || [];
    const planned = currentFinalQuoteData?.planned_overheads || [];
    const chargesInr = currentFinalQuoteData?.final_quote_inr != null
        ? Math.round(currentFinalQuoteData.final_quote_inr)
        : initialInr;

    const overheadTotals = typeof sumPlannedOverheads === 'function'
        ? sumPlannedOverheads(planned, containers)
        : { lineSide: 0, clientSide: 0 };
    const lineOh = overheadTotals.lineSide || 0;
    const clientOh = overheadTotals.clientSide || 0;
    const hasOverheads = lineOh > 0 || clientOh > 0;
    const finalInr = chargesInr != null ? chargesInr + lineOh : null;

    setInr('display_initial_quote', initialInr);
    setInr('display_final_quote', finalInr);

    const showBreakdown = !!currentFinalQuoteData && hasOverheads;
    const toggleRow = (id, show) => {
        const el = document.getElementById(id);
        if (el) el.style.display = show ? 'grid' : 'none';
    };
    toggleRow('row_final_quote_charges', showBreakdown);
    toggleRow('row_final_quote_overhead_line', lineOh > 0);
    toggleRow('row_final_quote_overhead_client', clientOh > 0);
    if (showBreakdown) setInr('display_final_quote_charges', chargesInr);
    if (lineOh > 0) setInr('display_final_quote_overhead_line', lineOh);
    if (clientOh > 0) setInr('display_final_quote_overhead_client', clientOh);

    const previewWrap = document.getElementById('final_quote_overheads_preview_wrap');
    const previewHost = document.getElementById('final_quote_overheads_preview');
    if (previewWrap && previewHost) {
        if (hasOverheads && typeof renderPlannedOverheadsPreview === 'function') {
            previewWrap.hidden = false;
            previewHost.innerHTML = renderPlannedOverheadsPreview(planned, containers, escapeHtml);
        } else {
            previewWrap.hidden = true;
            previewHost.innerHTML = '';
        }
    }
}

window.onFinalQuoteSaved = function (finalQuote) {
    currentFinalQuoteData = finalQuote;
    refreshQuoteSnapshotDisplays();
};

/**
 * Populate Invoice Summary section
 */
function populateInvoiceInfo() {
    if (!currentPricingData) {
        console.warn('⚠️ No pricing data available');
        return;
    }

    const setTextContent = (id, value) => {
        const element = document.getElementById(id);
        if (element) {
            element.textContent = (value !== undefined && value !== null && value !== '') ? value : '-';
        }
    };

    setTextContent('display_quote_number', currentPricingData.quote_name || currentPricingData.id);
    setTextContent('display_shipping_line', currentPricingData.shipping_line);
    setTextContent('display_incoterm', currentPricingData.incoterm);
    setTextContent('display_currency', currentPricingData.rate_currency || 'USD');
    setTextContent('display_pol', currentPricingData.port_of_loading);
    setTextContent('display_pod', currentPricingData.port_of_discharge);

    // Transit time
    if (currentPricingData.transit_time_days) {
        setTextContent('display_transit_time', `${currentPricingData.transit_time_days} days`);
    }

    // Free days
    if (currentPricingData.destination_free_days) {
        setTextContent('display_free_days', `${currentPricingData.destination_free_days} days`);
    }

    // Financial information
    if (currentPricingData.total_origin_charges_inr) {
        setTextContent('display_origin_charges', `₹${currentPricingData.total_origin_charges_inr.toLocaleString()}`);
    }

    if (currentPricingData.total_destination_charges_usd) {
        setTextContent('display_dest_charges', `$${currentPricingData.total_destination_charges_usd.toLocaleString()}`);
    }

    refreshQuoteSnapshotDisplays();

    console.log('✅ Invoice information populated');
}

/**
 * Update the date in the status checklist when a checkbox is toggled
 * @param {HTMLInputElement} checkbox - The checkbox element
 * @param {string} dateElementId - ID of the date display element
 */
function updateStatusDate(checkbox, dateElementId) {
    const dateElement = document.getElementById(dateElementId);
    if (!dateElement) return;

    if (checkbox.checked) {
        // If it's already checked and has a value, don't override (constant time principle)
        if (dateElement.textContent !== '-' && dateElement.textContent !== '') return;

        const now = new Date();
        const dateString = now.toLocaleDateString('en-GB', {
            day: '2-digit',
            month: 'short',
            year: 'numeric',
            hour: '2-digit',
            minute: '2-digit'
        });
        dateElement.textContent = dateString;
        dateElement.style.color = 'var(--primary)';
        dateElement.style.fontWeight = '600';
    } else {
        dateElement.textContent = '-';
        dateElement.style.color = 'var(--text-secondary)';
        dateElement.style.fontWeight = 'normal';
    }

    // Save state after update
    saveChecklistState();

    // Check all dependencies
    checkAllDependencies();
}

/**
 * Toggle the SOB date picker input based on checkbox state
 * @param {HTMLInputElement} checkbox - The SOB checkbox element
 */
function toggleSobDatePicker(checkbox) {
    const dateInput = document.getElementById('date_sob');
    if (!dateInput) return;

    if (checkbox.checked) {
        // Remove disabled attribute entirely
        dateInput.removeAttribute('disabled');
        // Force all style properties to enabled state
        dateInput.style.cssText = `
            padding: 5px 8px;
            font-size: 12px;
            border: 2px solid var(--primary);
            border-radius: 6px;
            color: var(--navy-800);
            background: white;
            width: 140px;
            transition: all 0.2s;
            cursor: pointer;
            opacity: 1;
            outline: none;
        `;
        // Default to today's date if not already set
        if (!dateInput.value) {
            const today = new Date();
            const yyyy = today.getFullYear();
            const mm = String(today.getMonth() + 1).padStart(2, '0');
            const dd = String(today.getDate()).padStart(2, '0');
            dateInput.value = `${yyyy}-${mm}-${dd}`;
        }
    } else {
        // Restore disabled attribute
        dateInput.setAttribute('disabled', '');
        // Force all style properties to disabled state
        dateInput.style.cssText = `
            padding: 5px 8px;
            font-size: 12px;
            border: 1px solid var(--border-light);
            border-radius: 6px;
            color: var(--navy-800);
            background: #f8fafc;
            width: 140px;
            transition: all 0.2s;
            cursor: not-allowed;
            opacity: 0.5;
        `;
        dateInput.value = '';
    }

    saveChecklistState();
    checkAllDependencies();
    if (dateId === 'date_shipping_invoice') {
        renderShippingInvoiceApproval({
            shipping_invoice: checkbox.checked ? true : null,
            shipping_invoice_approved: false,
        });
    }
}

function renderShippingInvoiceApproval(state) {
    const wrap = document.getElementById('shippingInvoiceApprovalWrap');
    const badge = document.getElementById('shippingInvoiceApprovalBadge');
    const btn = document.getElementById('btn_approve_shipping_invoice');
    if (!wrap || !badge || !btn) return;

    const hasInv = !!(state && state.shipping_invoice);
    if (!hasInv) {
        wrap.hidden = true;
        return;
    }
    wrap.hidden = false;

    const approved = typeof isShippingInvoiceApproved === 'function' && isShippingInvoiceApproved(state);
    if (approved) {
        const by = state.shipping_invoice_approved_by || 'Ops/Admin';
        badge.innerHTML = `<i class="fas fa-check-circle"></i> Approved for Create Invoice · ${escapeHtml(by)}`;
        badge.style.color = '#047857';
        wrap.style.background = '#ecfdf5';
        wrap.style.borderColor = '#a7f3d0';
        btn.style.display = 'none';
        return;
    }

    badge.style.color = '#92400e';
    wrap.style.background = '#fffbeb';
    wrap.style.borderColor = '#fde68a';
    const canApprove = typeof canApproveVendorShippingInvoice === 'function' && canApproveVendorShippingInvoice();
    badge.innerHTML = canApprove
        ? '<i class="fas fa-clock"></i> Approve below to send this job to Finance → Create Invoice'
        : '<i class="fas fa-clock"></i> Pending Rohit or Operations approval for Create Invoice';
    btn.style.display = canApprove ? 'inline-flex' : 'none';
}

async function approveShippingInvoiceForCreateInvoice(btn) {
    if (!currentEnquiryData?.id) return;
    const token = localStorage.getItem('token') || '';
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i> Approving…';
    }
    try {
        const res = await fetch(
            `${CONFIG.API_URL}/api/tracking/status/${currentEnquiryData.id}/approve-shipping-invoice`,
            {
                method: 'POST',
                headers: token ? { Authorization: `Bearer ${token}` } : {},
            }
        );
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            const msg = body.detail || 'Approval failed';
            if (typeof showModal === 'function') showModal('Could not approve', msg, 'error');
            else alert(msg);
            return;
        }
        const okMsg = 'This job can appear under Finance → Create Invoice (once BL is received).';
        if (typeof showModal === 'function') showModal('Approved', okMsg, 'success');
        else alert(okMsg);
        await loadChecklistState();
    } catch (e) {
        console.error(e);
        if (typeof showModal === 'function') showModal('Error', 'Network error while approving.', 'error');
        else alert('Network error while approving.');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="fas fa-user-check"></i> Approve for Create Invoice';
        }
    }
}

window.approveShippingInvoiceForCreateInvoice = approveShippingInvoiceForCreateInvoice;

/**
 * Enable/Disable rows based on milestones (SOB and Payment)
 */
function checkAllDependencies() {
    const sobChecked = document.getElementById('status_sob')?.checked;

    // 1. SOB Dependencies: Unlocks Shipping Invoice
    const sobDependentIds = ['status_shipping_invoice', 'btn_shipping_invoice'];
    sobDependentIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            el.disabled = !sobChecked;
            if (id.startsWith('status_')) el.style.cursor = sobChecked ? 'pointer' : 'not-allowed';
            else if (id.startsWith('btn_')) {
                el.style.opacity = sobChecked ? '1' : '0.6';
                el.style.cursor = sobChecked ? 'pointer' : 'not-allowed';
            }
        }
    });

    const rowShippingInv = document.getElementById('row_shipping_invoice');
    if (rowShippingInv) rowShippingInv.style.opacity = sobChecked ? '1' : '0.8';

    // 2. Payment Dependency: BL Received appears only after Payment to Shipping Line (pay_line) OR after SOB
    const isPaid = window.currentPaymentStatus === true;
    const isBLChecked = document.getElementById('status_bl_received')?.checked;

    const rowBL = document.getElementById('row_bl_received');
    const rowAddInvoices = document.getElementById('row_additional_invoices');

    if (rowBL) {
        // Show BL row if paid OR if it was already checked OR if SOB is done
        if (isPaid || isBLChecked || sobChecked) {
            rowBL.style.display = 'block';
            document.getElementById('status_bl_received').disabled = false;
            document.getElementById('status_bl_received').style.cursor = 'pointer';
            document.getElementById('btn_bl_received').disabled = false;
            document.getElementById('btn_bl_received').style.opacity = '1';
            document.getElementById('btn_bl_received').style.cursor = 'pointer';

            if (rowAddInvoices && !trackingBookingCancelled) {
                rowAddInvoices.style.display = 'table-row';
            }
        } else {
            rowBL.style.display = 'none';
            if (rowAddInvoices && !trackingBookingCancelled) {
                rowAddInvoices.style.display = 'none';
            }
        }
    }
}

/**
 * Toggle visibility of detail row if parent row is visible
 */
function toggleDetailRow(checkbox, rowId) {
    const detailRow = document.getElementById(rowId);
    if (!detailRow) return;

    // Only show if checkbox is checked AND parent row is visible (or will be shown)
    if (checkbox.checked) {
        // If it's a <tr> use table-row, else use block
        detailRow.style.display = detailRow.tagName === 'TR' ? 'table-row' : 'block';
    } else {
        detailRow.style.display = 'none';
        const inputs = detailRow.querySelectorAll('input');
        inputs.forEach(input => input.value = '');
    }

    saveChecklistState();
}

/**
 * Get the current state of all checkboxes and dates
 */
function getChecklistState() {
    const checklistItems = [
        'booking_confirmed', 'booking_placed', 'booking_finalized',
        'container_picked', 'stuffing_done',
        'draft_si', 'si_submitted', 'shipping_bill', 'container_gated',
        'sob', 'shipping_invoice', 'bl_received'
    ];

    const state = {};
    checklistItems.forEach(item => {
        const checkbox = document.getElementById(`status_${item}`);
        const dateEl = document.getElementById(`date_${item}`);

        if (checkbox) {
            // SOB uses a date input; read its value differently
            if (item === 'sob') {
                state[item] = {
                    checked: checkbox.checked,
                    date: dateEl ? (dateEl.value || '-') : '-'
                };
            } else {
                state[item] = {
                    checked: checkbox.checked,
                    date: dateEl ? dateEl.textContent : '-'
                };
            }
        }
    });

    // Add metadata fields
    state.si_number = document.getElementById('si_number')?.value || '';
    state.consignee = document.getElementById('bl_consignee')?.value || '';
    if (trackingBookingCancelled) {
        state.port_of_origin = document.getElementById('cancelled_origin')?.value?.trim() || '';
        state.final_destination = document.getElementById('cancelled_destination')?.value?.trim() || '';
        state.vessel = document.getElementById('cancelled_vessel')?.value?.trim() || '';
        state.master_number = document.getElementById('cancelled_master_number')?.value?.trim() || '';
    } else {
        state.port_of_origin = document.getElementById('bl_port_origin')?.value || '';
        state.final_destination = document.getElementById('bl_final_dest')?.value || '';
        state.vessel = document.getElementById('bl_vessel')?.value || '';
        state.master_number = document.getElementById('bl_master_number')?.value || '';
    }
    state.voyage = document.getElementById('bl_voyage')?.value || '';
    state.etd = document.getElementById('bl_etd')?.value || '';
    state.eta = document.getElementById('bl_eta')?.value || '';
    state.container_number = document.getElementById('bl_container_number')?.value || '';

    return state;
}

/**
 * Save the current state of all checkboxes and dates to localStorage and Backend
 */
// Every save sends the whole checklist, so saving before the server's copy has
// loaded would clear milestones that are already done.
let checklistLoadedFromServer = false;

function setTrackingSaveError(message) {
    let banner = document.getElementById('trackingSaveError');
    if (!message) {
        banner?.remove();
        return;
    }
    if (!banner) {
        banner = document.createElement('div');
        banner.id = 'trackingSaveError';
        banner.setAttribute('role', 'alert');
        banner.style.cssText = 'position:sticky;top:0;z-index:20;margin-bottom:16px;padding:14px 16px;border-radius:8px;background:#fee2e2;color:#991b1b;font-weight:600;';
        const host = document.querySelector('.upload-track-container') || document.getElementById('mainContent') || document.body;
        host.prepend(banner);
    }
    banner.textContent = message;
}

/** Returns false when the checklist could not be saved. */
async function saveChecklistState() {
    if (!currentEnquiryData?.id || !trackingQuoteConfirmed || trackingBookingCancelled) return true;
    if (!checklistLoadedFromServer) {
        setTrackingSaveError('Not saved: the saved checklist has not loaded. Reload the page, then make your change again.');
        return false;
    }

    const state = getChecklistState();
    localStorage.setItem(`checklist_${currentEnquiryData.id}`, JSON.stringify(state));
    console.log('💾 Checklist state saved to localStorage');

    try {
        const response = await fetch(`${CONFIG.API_URL}/api/tracking/status/${currentEnquiryData.id}`, {
            method: 'POST',
            headers: apiJsonHeaders(),
            body: JSON.stringify(state)
        });
        if (response.ok) {
            console.log('✅ Checklist state synced with backend');
            setTrackingSaveError('');
            if (state.sob?.checked && typeof notifyTrackingParentRefresh === 'function') {
                notifyTrackingParentRefresh({ moveToCompleted: true });
            }
            return true;
        }
        const err = await response.json().catch(() => ({}));
        const reason = typeof err.detail === 'string' ? err.detail : 'The server refused the change.';
        setTrackingSaveError(`Last change not saved. ${reason}`);
    } catch (e) {
        console.error('❌ Failed to sync checklist state with backend:', e);
        setTrackingSaveError('Last change not saved. Check your connection, then make the change again.');
    }
    return false;
}

/**
 * Load and apply saved checklist state from backend (Source of Truth) or localStorage (Fallback)
 */
async function loadChecklistState() {
    if (!currentEnquiryData?.id) return;

    try {
        // 1. Try fetching from backend first (Source of Truth)
        const response = await fetch(`${CONFIG.API_URL}/api/tracking/status/${currentEnquiryData.id}`);
        if (response.ok) {
            const backendStatus = await response.json();
            checklistLoadedFromServer = true;
            if (backendStatus) {
                applyChecklistState(backendStatus, true);
                updateBookingCancelledPanel(backendStatus);
                console.log('🔄 Checklist state restored from backend');
                return;
            }
        }
    } catch (e) {
        console.warn('Backend status fetch failed, falling back to localStorage:', e);
    }

    // 2. Fallback to localStorage
    const savedState = localStorage.getItem(`checklist_${currentEnquiryData.id}`);
    if (savedState) {
        try {
            const state = JSON.parse(savedState);
            applyChecklistState(state, false);
            console.log('🔄 Checklist state restored from localStorage');
        } catch (e) {
            console.error('Error parsing localStorage state:', e);
        }
    } else {
        // Even if no state found, ensure dependencies are checked once
        checkAllDependencies();
    }
}

function formatChecklistDateDisplay(dateValue) {
    if (!dateValue || dateValue === '-') return '-';
    if (typeof dateValue === 'string' && dateValue.includes('T')) {
        const d = new Date(dateValue);
        if (Number.isNaN(d.getTime())) return '-';
        const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        return `${d.getDate()} ${months[d.getMonth()]} ${d.getFullYear().toString().slice(-2)}, ${d.getHours().toString().padStart(2, '0')}:${d.getMinutes().toString().padStart(2, '0')}`;
    }
    return String(dateValue);
}

/**
 * Apply status data to the DOM
 */
function applyChecklistState(state, isBackend = false) {
    if (!state) return;

    const checklistItems = [
        'booking_confirmed', 'booking_placed', 'booking_finalized',
        'container_picked', 'stuffing_done',
        'draft_si', 'si_submitted', 'shipping_bill', 'container_gated',
        'sob', 'shipping_invoice', 'bl_received'
    ];

    // Check for payment status
    window.currentPaymentStatus = !!state.pay_line;

    checklistItems.forEach(item => {
        const checkbox = document.getElementById(`status_${item}`);
        const dateEl = document.getElementById(`date_${item}`);

        if (!checkbox) return;

        let isChecked = isBackend ? !!state[item] : !!state[item]?.checked;
        let dateValue = isBackend ? state[item] : state[item]?.date;

        if (item === 'booking_confirmed') {
            if (!dateEl) return;
            if (!dateValue && isBackend && currentEnquiryData?.created_at) {
                dateValue = currentEnquiryData.created_at;
            }
            const formatted = formatChecklistDateDisplay(dateValue);
            dateEl.textContent = formatted;
            if (formatted !== '-') {
                dateEl.style.color = 'var(--primary)';
                dateEl.style.fontWeight = '600';
            }
            return;
        }

        if (item === 'sob') {
            // SOB uses a date input picker — restore accordingly
            checkbox.checked = isChecked;
            const dateInput = document.getElementById('date_sob');
            if (dateInput) {
                if (isChecked) {
                    dateInput.disabled = false;
                    dateInput.style.cursor = 'pointer';
                    dateInput.style.opacity = '1';
                    dateInput.style.background = 'white';
                    dateInput.style.borderColor = 'var(--primary)';

                    // Restore date from backend ISO or local string
                    if (dateValue && dateValue !== '-') {
                        const dateOnly = typeof dateValue === 'string' && dateValue.includes('T')
                            ? dateValue.split('T')[0]
                            : dateValue;
                        if (dateOnly) dateInput.value = dateOnly;
                    }
                } else {
                    dateInput.disabled = true;
                    dateInput.style.opacity = '0.5';
                    dateInput.style.cursor = 'not-allowed';
                    dateInput.value = '';
                }
            }
        } else {
            // Default restoration
            checkbox.checked = isChecked;
            if (dateEl) {
                dateEl.textContent = formatChecklistDateDisplay(dateValue);

                if (isChecked && dateEl.textContent !== '-') {
                    dateEl.style.color = 'var(--primary)';
                    dateEl.style.fontWeight = '600';
                }
            }
        }

        // Handle detail row visibility
        if (checkbox.checked) {
            const detailRowId = `details_${item}`;
            const detailRow = document.getElementById(detailRowId);
            if (detailRow) {
                detailRow.style.display = (item === 'bl_received') ? 'block' : 'table-row';
            }
        }
    });

    // Populate metadata fields
    const metadataMapping = {
        'si_number': 'si_number',
        'consignee': 'bl_consignee',
        'port_of_origin': 'bl_port_origin',
        'final_destination': 'bl_final_dest',
        'master_number': 'bl_master_number',
        'vessel': 'bl_vessel',
        'voyage': 'bl_voyage',
        'etd': 'bl_etd',
        'eta': 'bl_eta',
        'container_number': 'bl_container_number'
    };

    Object.entries(metadataMapping).forEach(([backendKey, elementId]) => {
        const el = document.getElementById(elementId);
        if (!el || !Object.prototype.hasOwnProperty.call(state, backendKey)) return;
        let value = state[backendKey];
        if (value == null) value = '';
        if ((backendKey === 'etd' || backendKey === 'eta') && typeof value === 'string' && value.includes('T')) {
            value = value.split('T')[0];
        }
        el.value = value;
    });

    applyCancelledRouteFieldsFromStatus(state);

    // Ensure dependencies are applied AFTER applying state
    checkAllDependencies();
    updateGenerateHblRowVisibility();
    renderShippingInvoiceApproval(state);
}

// Interim display until loadChecklistState applies booking_confirmed from the API.
function updateInitialStatus() {
    if (!currentEnquiryData) return;
    const dateEl = document.getElementById('date_booking_confirmed');
    if (!dateEl) return;
    const formatted = formatChecklistDateDisplay(currentEnquiryData.created_at);
    if (formatted === '-') return;
    dateEl.textContent = formatted;
    dateEl.style.color = 'var(--primary)';
    dateEl.style.fontWeight = '600';
}

// ==========================================
// File Upload Handling
// ==========================================

/**
 * Handle file selection and display filename
 * @param {HTMLInputElement} input - File input element
 * @param {string} displayId - ID of element to display filename
 */
function handleFileUpload(input, displayId) {
    const file = input.files[0];
    const displayElement = document.getElementById(displayId);

    if (!displayElement) return;

    const fileKey = input.id.replace('Upload', '');

    if (file) {
        // Validate file size (2MB max)
        const maxSize = 2 * 1024 * 1024; // 2MB in bytes
        if (file.size > maxSize) {
            showModal('File Validation', 'File size exceeds 2MB limit. Please choose a smaller file.', 'warning');
            input.value = '';
            displayElement.innerHTML = '';
            return;
        }

        // Validate file type
        const allowedTypes = [
            'application/pdf',
            'image/jpeg',
            'image/jpg',
            'image/png',
            'application/msword',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        ];

        if (!allowedTypes.includes(file.type)) {
            showModal('File Validation', 'Invalid file type. Please upload PDF, JPG, PNG, DOC, or DOCX files only.', 'warning');
            input.value = '';
            displayElement.innerHTML = '';
            return;
        }

        // Store file reference
        uploadedFiles[fileKey] = file;

        // Automatically tick the corresponding status checkbox if it exists
        const mapping = {
            'clientConfirm': 'booking_confirmed',
            'booking': 'booking_finalized',
            'si': 'si_submitted',
            'shippingBill': 'shipping_bill',
            'shippingInvoice': 'shipping_invoice',
            'bl': 'bl_received'
        };

        const statusKey = mapping[fileKey];
        if (statusKey) {
            const checkbox = document.getElementById(`status_${statusKey}`);
            if (checkbox && !checkbox.checked) {
                checkbox.checked = true;
                updateStatusDate(checkbox, `date_${statusKey}`);

                // If it's a detail row toggle, handled inside updateStatusDate/saveChecklistState chain partially
                // or specific triggers like toggleDetailRow
                if (statusKey === 'si_submitted') toggleDetailRow(checkbox, 'details_si_submitted');
                if (statusKey === 'bl_received') toggleDetailRow(checkbox, 'details_bl_received');
            }
        }

        updateGenerateHblRowVisibility();
        updateUpdateQuoteRowVisibility();

        // Display filename with icon and size
        const fileSize = (file.size / 1024).toFixed(2); // KB
        const tempUrl = URL.createObjectURL(file);
        displayElement.innerHTML = `
            <div style="display: flex; align-items: center; gap: 8px; padding: 8px; background: white; border-radius: 4px; border: 1px solid var(--border-light); margin-top: 4px;">
                <i class="fas fa-file-${getFileIcon(file.type)}" style="color: var(--primary);"></i>
                <span style="flex: 1; font-weight: 500; font-size: 11px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" title="${file.name}">${file.name}</span>
                <a href="${tempUrl}" target="_blank" rel="noopener noreferrer" style="color: var(--primary); text-decoration: none; font-size: 11px; font-weight: 600; display: flex; align-items: center; gap: 4px; padding: 2px 4px;">
                    <i class="fas fa-eye"></i> View
                </a>
                <button type="button" onclick="removeFile('${input.id}', '${displayId}')" 
                    style="background: none; border: none; color: var(--danger); cursor: pointer; padding: 4px;">
                    <i class="fas fa-times"></i>
                </button>
            </div>
        `;

        if (displayId === 'blFileName') {
            setBlReceivedViewLink(tempUrl);
        }

        console.log(`✅ File selected: ${file.name} (${fileSize} KB) for ${fileKey}`);
    } else {
        displayElement.innerHTML = '';
        delete uploadedFiles[fileKey];
        if (displayId === 'blFileName') {
            hideBlReceivedViewLink();
        }
    }
}

/**
 * Get appropriate icon based on file type
 */
function getFileIcon(fileType) {
    if (fileType.includes('pdf')) return 'pdf';
    if (fileType.includes('image')) return 'image';
    if (fileType.includes('word') || fileType.includes('document')) return 'word';
    return 'file';
}

/**
 * Remove uploaded file
 */
function removeFile(inputId, displayId) {
    const input = document.getElementById(inputId);
    const displayElement = document.getElementById(displayId);

    if (input) input.value = '';
    if (displayElement) displayElement.innerHTML = '';

    const fileKey = inputId.replace('Upload', '');
    delete uploadedFiles[fileKey];

    if (fileKey === 'bl') {
        hideBlReceivedViewLink();
    }

    // Automatically uncheck the corresponding status checkbox if it exists
    const mapping = {
        'clientConfirm': 'booking_confirmed',
        'booking': 'booking_finalized',
        'draftSi': 'draft_si',
        'si': 'si_submitted',
        'shippingBill': 'shipping_bill',
        'shippingInvoice': 'shipping_invoice',
        'bl': 'bl_received'
    };

    const statusKey = mapping[fileKey];
    if (statusKey) {
        const checkbox = document.getElementById(`status_${statusKey}`);
        if (checkbox) {
            checkbox.checked = false;
            const dateElement = document.getElementById(`date_${statusKey}`);
            if (dateElement) {
                dateElement.textContent = '-';
                dateElement.style.color = 'var(--text-secondary)';
                dateElement.style.fontWeight = 'normal';
            }

            if (statusKey === 'si_submitted') toggleDetailRow(checkbox, 'details_si_submitted');
            if (statusKey === 'bl_received') toggleDetailRow(checkbox, 'details_bl_received');

            saveChecklistState();
        }
    }

    updateGenerateHblRowVisibility();

    console.log(`🗑️ File removed: ${fileKey}`);
}

// ==========================================
// Save Tracking Data
// ==========================================

/**
 * Save tracking details and uploaded documents
 */
async function saveTracking() {
    if (!currentEnquiryData?.id) {
        showModal('Error', 'Enquiry not loaded. Please refresh the page.', 'error');
        return;
    }
    if (!trackingQuoteConfirmed) {
        showModal('Quote not confirmed', 'Confirm the quote first. Tracking is available only after the quote is locked.', 'warning');
        return;
    }

    // Persist checklist/metadata (container no., BL fields, SI number) before file upload
    if (!(await saveChecklistState())) {
        showModal('Tracking not saved', 'The checklist could not be saved, so no files were uploaded. See the message at the top of the page, then try again.', 'error');
        return;
    }

    const trackingData = {
        enquiry_id: currentEnquiryData.id,
        quote_id: currentPricingData?.id,
        checklist_state: getChecklistState()
    };

    console.log('📦 Tracking data to save:', trackingData);
    console.log('📎 Uploaded files:', Object.keys(uploadedFiles));

    // Create FormData for file upload
    const formData = new FormData();
    formData.append('tracking_data', JSON.stringify(trackingData));

    // Append all uploaded files
    Object.entries(uploadedFiles).forEach(([key, file]) => {
        // Backend expects `bol` for Bill of Lading; file input key from blUpload is `bl`.
        const formKey = key === 'bl' ? 'bol' : key;
        formData.append(formKey, file);
    });

    try {
        // TODO: Replace with actual backend endpoint
        const response = await fetch(`${CONFIG.API_URL}/api/tracking/`, {
            method: 'POST',
            headers: apiAuthHeaders(),
            body: formData
        });

        if (response.ok) {
            const result = await response.json();
            console.log('✅ Tracking data saved:', result);

            await saveChecklistState();
            await loadChecklistState();

            showModal('Success', 'Tracking saved successfully!', 'success');
        } else {
            const error = await response.json();
            console.error('❌ Error saving tracking data:', error);
            showModal('Error', 'Error saving tracking: ' + (error.detail || 'Unknown error'), 'error');
        }
    } catch (error) {
        console.error('❌ Error:', error);
        showModal('Connection Error', 'Error connecting to server. Data saved locally but not uploaded.', 'error');

        // Save to localStorage as backup
        localStorage.setItem('pendingTrackingData', JSON.stringify({
            trackingData,
            fileNames: Object.keys(uploadedFiles)
        }));
    }
}

// ==========================================
// Additional Charges & Payments Modal Logic
// ==========================================
function openAdditionalChargeModal() {
    document.getElementById('additionalChargeModal').style.display = 'block';
    // Set default date to today
    document.getElementById('add_charge_date').value = new Date().toISOString().split('T')[0];
}

function closeAdditionalChargeModal() {
    document.getElementById('additionalChargeModal').style.display = 'none';
}

async function submitAdditionalCharge() {
    const desc = document.getElementById('add_charge_desc').value;
    const amount = parseFloat(document.getElementById('add_charge_amount').value);
    const date = document.getElementById('add_charge_date').value;
    const utr = document.getElementById('add_charge_utr').value;

    if (!desc || isNaN(amount) || !date || !utr) {
        alert('Please fill all details');
        return;
    }

    const payload = {
        enquiry_id: currentEnquiryData.id,
        utr_number: utr,
        payment_date: date,
        amount: amount,
        currency: 'INR',
        description: desc,
        payment_type: 'Additional'
    };

    try {
        const res = await fetch(`${CONFIG.API_URL}/api/finance/shipping-payment`, {
            method: 'POST',
            headers: apiJsonHeaders(),
            body: JSON.stringify(payload)
        });

        if (res.ok) {
            closeAdditionalChargeModal();
            showModal('Success', 'Additional payment recorded', 'success');
            await fetchAdditionalPayments(currentEnquiryData.id);
            // Reload checklist state to pick up the updated pay_line flag
            await loadChecklistState();
        }
    } catch (e) { console.error(e); }
}

async function fetchAdditionalPayments(enquiryId) {
    const list = document.getElementById('additionalPaymentsList');
    if (!list) return;

    try {
        const res = await fetch(`${CONFIG.API_URL}/api/finance/shipping-payment/${enquiryId}`);
        if (res.ok) {
            const payments = await res.json();
            list.innerHTML = '';

            payments.forEach(p => {
                const utrDisplay = (Array.isArray(p.utr_number) ? p.utr_number : (p.utr_number ? [p.utr_number] : []))
                    .filter(Boolean)
                    .join(', ') || '—';
                const dates = Array.isArray(p.payment_date) ? p.payment_date : (p.payment_date ? [p.payment_date] : []);
                const lastDate = dates.length ? dates[dates.length - 1] : null;
                const card = document.createElement('div');
                card.style.cssText = 'background: white; border: 1.5px solid #e2e8f0; border-radius: 8px; padding: 12px; box-shadow: 0 1px 2px rgba(0,0,0,0.05);';
                card.innerHTML = `
                    <div style="font-size: 11px; color: var(--text-tertiary); margin-bottom: 4px; display: flex; justify-content: space-between;">
                        <span>${p.payment_type} Payment</span>
                        <span style="color: var(--success); font-weight: 700;">RECORDED</span>
                    </div>
                    <div style="font-size: 13px; font-weight: 700; color: var(--navy-800); margin-bottom: 8px;">${p.description || 'Shipping Line Payment'}</div>
                    <div style="display: grid; grid-template-columns: 1fr; gap: 4px; font-size: 11px; color: var(--text-secondary);">
                        <div style="display: flex; justify-content: space-between;">
                            <span>UTR:</span> <span style="font-weight: 600; color: var(--navy-700);">${utrDisplay}</span>
                        </div>
                        <div style="display: flex; justify-content: space-between;">
                            <span>Date:</span> <span style="font-weight: 600;">${lastDate ? new Date(lastDate).toLocaleDateString() : '—'}</span>
                        </div>
                        <div style="display: flex; justify-content: space-between; margin-top: 4px; padding-top: 4px; border-top: 1px dashed #e2e8f0;">
                            <span>Amount:</span> <span style="font-weight: 800; color: var(--primary); font-size: 12px;">₹${p.amount.toLocaleString()}</span>
                        </div>
                    </div>
                `;
                list.appendChild(card);
            });
        }
    } catch (e) { console.error(e); }
}

function handleAdditionalInvoiceUpload(input) {
    if (input.files && input.files[0]) {
        // Show file name
        document.getElementById('additionalInvoiceFileName').innerText = input.files[0].name;

        // Visual feedback for upload button
        const btn = document.getElementById('btn_additional_invoice');
        if (btn) {
            btn.innerHTML = '<i class="fas fa-check" style="color: var(--success); font-size: 11px;"></i> Document Selected';
        }
    }
}


function onAdditionalInvoiceCurrencyChange() {
    const curr = (document.getElementById('add_inv_currency')?.value || 'INR').toUpperCase();
    const roeInput = document.getElementById('add_inv_roe');
    if (!roeInput) return;
    if (curr === 'INR') {
        roeInput.value = '1';
        roeInput.readOnly = true;
        roeInput.style.background = '#f1f5f9';
    } else {
        roeInput.readOnly = false;
        roeInput.style.background = 'white';
        const current = parseFloat(roeInput.value);
        if (!Number.isFinite(current) || current <= 0 || current === 1) {
            const quoteRoe = additionalInvoiceQuoteRoe();
            if (quoteRoe) {
                roeInput.value = String(quoteRoe);
                roeInput.placeholder = 'Ocean freight ROE';
            } else {
                roeInput.value = '';
                roeInput.placeholder = 'Enter ROE';
            }
        }
    }
    updateAdditionalInvoiceInrHint();
}

async function saveAdditionalInvoiceDetails() {
    const currency = (document.getElementById('add_inv_currency')?.value || 'INR').toUpperCase();
    const roeRaw = document.getElementById('add_inv_roe')?.value;
    const fileInput = document.getElementById('additionalInvoiceUpload');
    const collected = collectAdditionalInvoiceCharges();

    const charges = [];
    for (const row of collected) {
        if (!row.charge_details && !row.hsn_sac && !row.amount) continue;
        const amount = parseFloat(row.amount);
        let hsn = row.hsn_sac;
        if (!hsn && typeof resolveHsnSac === 'function') {
            hsn = resolveHsnSac(row.charge_details, '') || '';
        }
        if (!row.charge_details || !hsn || !Number.isFinite(amount) || amount <= 0) {
            alert('Each charge needs details, HSN/SAC, and an amount.');
            return;
        }
        charges.push({
            charge_details: row.charge_details,
            hsn_sac: hsn,
            amount,
        });
    }
    if (!charges.length) {
        alert('Add at least one charge (details, HSN/SAC, and amount).');
        return;
    }

    let roe = currency === 'INR' ? 1 : parseFloat(roeRaw);
    if (currency !== 'INR' && (!Number.isFinite(roe) || roe <= 0 || roe === 1)) {
        const quoteRoe = additionalInvoiceQuoteRoe();
        if (quoteRoe) roe = quoteRoe;
    }
    if (!Number.isFinite(roe) || roe <= 0 || (currency !== 'INR' && roe === 1)) {
        alert('Enter a valid ROE (ocean freight rate) for non-INR currencies. 1.00 is not used for USD.');
        return;
    }

    const totalAmount = charges.reduce((sum, c) => sum + Number(c.amount), 0);
    const metadataObj = {
        charge_details: charges.map((c) => c.charge_details).join(', '),
        hsn_sac: charges[0].hsn_sac,
        amount: charges.length === 1 ? charges[0].amount : totalAmount,
        currency,
        roe,
        charges: charges.map((c) => ({
            charge_details: c.charge_details,
            hsn_sac: c.hsn_sac,
            amount: c.amount,
            currency,
            roe,
        })),
    };

    const isEdit = editingAdditionalDocId != null;
    if (!isEdit && (!fileInput.files || !fileInput.files[0])) {
        alert('Please upload a file first');
        return;
    }

    const formData = new FormData();
    formData.append('metadata', JSON.stringify(metadataObj));
    if (!isEdit) {
        formData.append('document_type', 'additionalInvoice');
        formData.append('enquiry_id', currentEnquiryData.id);
    }
    if (fileInput.files && fileInput.files[0]) {
        formData.append('file', fileInput.files[0]);
    }

    try {
        const url = isEdit
            ? `${CONFIG.API_URL}/api/tracking/additional-invoice/${editingAdditionalDocId}`
            : `${CONFIG.API_URL}/api/tracking/upload-single`;
        const res = await fetch(url, {
            method: isEdit ? 'PATCH' : 'POST',
            headers: apiAuthHeaders(),
            body: formData,
        });

        if (res.ok) {
            showModal('Success', isEdit ? 'Additional invoice updated' : 'Additional invoice uploaded and saved', 'success');
            clearAdditionalInvoiceEditMode();

            // Basic UI reset/feedback
            const detailsForm = document.getElementById('details_additional_invoice');
            if (detailsForm) {
                detailsForm.style.display = 'none';
            }

            // Reset upload button
            const btn = document.getElementById('btn_additional_invoice');
            if (btn) {
                btn.classList.remove('uploaded');
                btn.innerHTML = '<i class="fas fa-file-upload"></i> Select Document';
                btn.style.cssText = 'padding: 6px 12px; font-size: 12px; font-weight: 600; border-radius: 6px; border: 1px solid #e2e8f0; color: #334155; background: white; display: flex; align-items: center; gap: 6px;';
            }
            const nameDiv = document.getElementById('additionalInvoiceFileName');
            if (nameDiv) nameDiv.innerText = 'No file chosen';

            fileInput.value = '';
            const currSelect = document.getElementById('add_inv_currency');
            if (currSelect) currSelect.value = 'INR';
            const roeInput = document.getElementById('add_inv_roe');
            if (roeInput) {
                roeInput.value = '1';
                roeInput.readOnly = true;
                roeInput.style.background = '#f1f5f9';
            }
            resetAdditionalInvoiceChargeRows();
            updateAdditionalInvoiceInrHint();

            // Refresh documents list
            document.getElementById('additionalInvoicesList').innerHTML = '';
            await fetchUploadedDocuments(currentEnquiryData.id);
        } else {
            const error = await res.json();
            showModal('Error', 'Failed to upload: ' + (error.detail || 'Unknown error'), 'error');
        }
    } catch (e) {
        console.error(e);
        showModal('Error', 'Failed to save additional invoice details', 'error');
    }
}

window.addEventListener('message', (event) => {
    if (event.data?.type === 'final-quote-saved' && event.data.finalQuote) {
        if (typeof window.onFinalQuoteSaved === 'function') {
            window.onFinalQuoteSaved(event.data.finalQuote);
        }
    }
});

function applyCancelledRouteFieldsFromStatus(state) {
    if (!state) return;
    const originEl = document.getElementById('cancelled_origin');
    const destEl = document.getElementById('cancelled_destination');
    const vesselEl = document.getElementById('cancelled_vessel');
    const masterEl = document.getElementById('cancelled_master_number');
    if (!originEl && !destEl && !vesselEl && !masterEl) return;

    const originVal = (state.port_of_origin || '').trim()
        || (currentEnquiryData?.origin || '').trim();
    const destVal = (state.final_destination || '').trim()
        || (currentEnquiryData?.destination || '').trim();
    const vesselVal = (state.vessel || '').trim()
        || (currentEnquiryData?.vessel || '').trim();
    const masterVal = (state.master_number || '').trim();

    if (originEl) originEl.value = originVal;
    if (destEl) destEl.value = destVal;
    if (vesselEl) vesselEl.value = vesselVal;
    if (masterEl) masterEl.value = masterVal;
}

async function saveCancelledRouteDetails() {
    if (!currentEnquiryData?.id || !trackingBookingCancelled || !trackingQuoteConfirmed) return;

    const payload = {
        port_of_origin: document.getElementById('cancelled_origin')?.value?.trim() || '',
        final_destination: document.getElementById('cancelled_destination')?.value?.trim() || '',
        vessel: document.getElementById('cancelled_vessel')?.value?.trim() || '',
        master_number: document.getElementById('cancelled_master_number')?.value?.trim() || '',
    };

    const blOrigin = document.getElementById('bl_port_origin');
    const blDest = document.getElementById('bl_final_dest');
    const blVessel = document.getElementById('bl_vessel');
    const blMaster = document.getElementById('bl_master_number');
    if (blOrigin) blOrigin.value = payload.port_of_origin;
    if (blDest) blDest.value = payload.final_destination;
    if (blVessel) blVessel.value = payload.vessel;
    if (blMaster) blMaster.value = payload.master_number;

    try {
        const response = await fetch(`${CONFIG.API_URL}/api/tracking/status/${currentEnquiryData.id}`, {
            method: 'POST',
            headers: apiJsonHeaders(),
            body: JSON.stringify(payload),
        });
        if (!response.ok) {
            const err = await response.json().catch(() => ({}));
            console.warn('Failed to save cancelled route details', err.detail || response.status);
        }
    } catch (e) {
        console.error('Failed to save cancelled route details', e);
    }
}

window.saveCancelledRouteDetails = saveCancelledRouteDetails;

function syncCancelledBookingUi(isCancelled) {
    const checklist = document.getElementById('shipmentChecklistSection');
    const cancelledSec = document.getElementById('cancelledAdditionalSection');
    const formRoot = document.getElementById('additionalInvoiceFormRoot');
    const cancelledHost = document.getElementById('cancelledAdditionalHost');
    const checklistHost = document.getElementById('checklistAdditionalHost');

    trackingBookingCancelled = !!isCancelled;

    if (formRoot && cancelledHost && checklistHost) {
        const host = isCancelled ? cancelledHost : checklistHost;
        if (formRoot.parentElement !== host) {
            host.appendChild(formRoot);
        }
    }

    if (checklist) {
        checklist.hidden = isCancelled;
        checklist.style.pointerEvents = isCancelled ? 'none' : '';
        checklist.style.opacity = isCancelled ? '0.45' : '';
        checklist.setAttribute('aria-hidden', isCancelled ? 'true' : 'false');
    }

    if (cancelledSec) {
        cancelledSec.hidden = !isCancelled;
    }

    const saveTrackingBtn = document.getElementById('saveTrackingBtn');
    if (saveTrackingBtn) {
        saveTrackingBtn.hidden = isCancelled;
        saveTrackingBtn.disabled = isCancelled;
    }

    if (isCancelled) {
        applyCancelledRouteFieldsFromStatus({
            port_of_origin: document.getElementById('bl_port_origin')?.value,
            final_destination: document.getElementById('bl_final_dest')?.value,
            vessel: document.getElementById('bl_vessel')?.value,
        });
    } else {
        hideCancelledAdditionalInvoiceForm();
        clearAdditionalInvoiceEditMode();
    }
}

function updateBookingCancelledPanel(status) {
    const panel = document.getElementById('bookingCancelledPanel');
    const btn = document.getElementById('toggleBookingCancelledBtn');
    const titleEl = document.getElementById('bookingCancelledTitle');
    const atEl = document.getElementById('bookingCancelledAt');
    if (!panel || !btn || !currentEnquiryData?.id) return;

    panel.hidden = false;
    const cancelledAt = status?.booking_cancelled_at;
    const isCancelled = !!cancelledAt;
    syncCancelledBookingUi(isCancelled);

    btn.textContent = isCancelled ? 'Restore booking' : 'Mark booking cancelled';
    btn.disabled = !trackingQuoteConfirmed;
    btn.setAttribute('aria-disabled', trackingQuoteConfirmed ? 'false' : 'true');

    if (titleEl) {
        titleEl.textContent = isCancelled ? 'Booking cancelled' : 'Active booking';
        titleEl.style.color = isCancelled ? 'var(--text-secondary)' : 'var(--navy-800)';
    }
    if (atEl) {
        if (isCancelled) {
            const d = new Date(cancelledAt);
            atEl.textContent = Number.isNaN(d.getTime())
                ? ''
                : `· ${d.toLocaleDateString()}`;
        } else {
            atEl.textContent = '';
        }
    }
    checkAllDependencies();
}

function showCancelledAdditionalInvoiceForm() {
    const details = document.getElementById('details_additional_invoice');
    if (details) details.style.display = 'block';
    const wrap = document.getElementById('add_inv_charge_rows');
    if (wrap && !wrap.querySelector('.add-inv-charge-row')) {
        resetAdditionalInvoiceChargeRows();
    }
    onAdditionalInvoiceCurrencyChange();
}

function hideCancelledAdditionalInvoiceForm() {
    const details = document.getElementById('details_additional_invoice');
    if (details) details.style.display = 'none';
    clearAdditionalInvoiceEditMode();
}

window.showCancelledAdditionalInvoiceForm = showCancelledAdditionalInvoiceForm;
window.hideCancelledAdditionalInvoiceForm = hideCancelledAdditionalInvoiceForm;

async function toggleBookingCancelledFromTracking() {
    if (!currentEnquiryData?.id || !trackingQuoteConfirmed) return;
    const btn = document.getElementById('toggleBookingCancelledBtn');
    const prevLabel = btn?.textContent;
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Saving…';
    }
    try {
        const token = localStorage.getItem('token') || '';
        const res = await fetch(
            `${CONFIG.API_URL}/api/enquiry/${currentEnquiryData.id}/booking-cancelled`,
            {
                method: 'PATCH',
                headers: token ? { Authorization: `Bearer ${token}` } : {},
            }
        );
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            showModal('Error', err.detail || 'Could not update booking status.', 'error');
            return;
        }
        const data = await res.json();
        const statusRes = await fetch(`${CONFIG.API_URL}/api/tracking/status/${currentEnquiryData.id}`);
        if (statusRes.ok) {
            const backendStatus = await statusRes.json();
            updateBookingCancelledPanel(backendStatus);
        } else {
            updateBookingCancelledPanel({
                booking_cancelled_at: data.booking_cancelled ? data.booking_cancelled_at : null,
            });
        }
        if (typeof notifyTrackingParentRefresh === 'function') {
            notifyTrackingParentRefresh({});
        }
        showModal(
            data.booking_cancelled ? 'Booking cancelled' : 'Booking restored',
            data.booking_cancelled
                ? 'Use Add charge to record any cancellation or detention fees.'
                : 'Shipment checklist is active again.',
            data.booking_cancelled ? 'info' : 'success'
        );
    } catch (e) {
        showModal('Network Error', e.message || 'Request failed', 'error');
    } finally {
        if (btn) {
            btn.disabled = !trackingQuoteConfirmed;
            btn.textContent = prevLabel || 'Mark booking cancelled';
        }
    }
}

window.toggleBookingCancelledFromTracking = toggleBookingCancelledFromTracking;
