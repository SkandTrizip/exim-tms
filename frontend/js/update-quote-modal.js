/**
 * Update Quote modal — post-SI revisions in Tracking.
 * Shows Initial Quote (read-only) vs Final Quote (editable).
 */

let uqState = {
    quoteId: null,
    initialQuote: null,
    finalContainers: [],
    plannedOverheads: [],
    overheadCatalog: [],
    payeeCatalog: [],
    shippingLineName: '',
    // Fallback cross-rates to INR, used until /api/exchange-rate/rates resolves.
    exchangeRates: { USD: 86.8, EUR: 94.35, GBP: 109.87, JPY: 0.55 },
    saving: false,
};

function getUqExchangeRate(curr) {
    if (curr === 'INR') return 1;
    return formatUqExRate(uqState.exchangeRates[curr] || 1);
}

function formatUqExRate(value) {
    const n = parseFloat(value);
    if (!Number.isFinite(n)) return 1;
    return Math.round(n * 100) / 100;
}

function displayUqExRate(value) {
    const n = formatUqExRate(value);
    return n === 1 ? '1' : n.toFixed(2);
}

function getUqChargeCurrencies() {
    return (CONFIG.CHARGE_CURRENCIES && CONFIG.CHARGE_CURRENCIES.length)
        ? CONFIG.CHARGE_CURRENCIES
        : ['USD', 'EUR', 'GBP', 'JPY', 'INR'];
}

let uqContext = {
    containerCount: null,
    hostedInParent: false,
};

function getUqContainerCount() {
    if (uqContext.containerCount != null) return uqContext.containerCount;
    if (typeof currentEnquiryData !== 'undefined' && currentEnquiryData?.container_count != null) {
        return currentEnquiryData.container_count;
    }
    return 1;
}

function ensureUpdateQuoteModalShell() {
    if (document.getElementById('updateQuoteModal')) return;

    const overlay = document.createElement('div');
    overlay.id = 'updateQuoteModal';
    overlay.className = 'update-quote-overlay';
    overlay.style.display = 'none';
    overlay.setAttribute('aria-hidden', 'true');
    overlay.addEventListener('click', (e) => {
        if (e.target === overlay) closeUpdateQuoteModal();
    });
    overlay.innerHTML = `
        <div class="update-quote-dialog" role="dialog" aria-modal="true" aria-labelledby="updateQuoteTitle">
            <div class="update-quote-header">
                <h2 id="updateQuoteTitle"><i class="fas fa-file-invoice-dollar" style="color:#059669"></i> Update Quote</h2>
                <button type="button" class="update-quote-close" onclick="closeUpdateQuoteModal()" aria-label="Close">
                    <i class="fas fa-times"></i>
                </button>
            </div>
            <div class="update-quote-body" id="uqModalBody">
                <div id="uqModalLoading" class="action-modal-loading" style="display:none;">
                    <i class="fas fa-spinner fa-spin"></i> Loading quote data…
                </div>
                <div id="uqModalContent">
                    <section class="uq-section" aria-labelledby="uqInitialHeading">
                        <div class="uq-section-title initial" id="uqInitialHeading">
                            <i class="fas fa-lock"></i> Initial Quote
                            <span class="uq-initial-badge">Confirmed at client sign-off</span>
                        </div>
                        <div id="uqInitialTables"></div>
                        <div class="uq-totals-grid" style="margin-top:12px;">
                            <div class="uq-total-card">
                                <label><i class="fas fa-ship"></i> Shipping Line Total (INR)</label>
                                <div class="amount" id="uqInitialLineTotal" style="color:#2563eb">₹0</div>
                            </div>
                            <div class="uq-total-card">
                                <label><i class="fas fa-plane"></i> Client Rate Total (INR)</label>
                                <div class="amount" id="uqInitialClientTotal" style="color:#374151">₹0</div>
                            </div>
                            <div class="uq-total-card highlight">
                                <label><i class="fas fa-money-bill-wave"></i> Initial Quote Total (INR)</label>
                                <div class="amount" id="uqInitialTotal">₹0</div>
                            </div>
                        </div>
                    </section>
                    <section class="uq-section" aria-labelledby="uqFinalHeading">
                        <div class="uq-section-title final" id="uqFinalHeading">
                            <i class="fas fa-pen"></i> Final Quote
                            <span class="uq-initial-badge" style="background:#ecfdf5;color:#059669;">Editable after SI</span>
                        </div>
                        <div id="uqFinalTables"></div>
                        <div class="uq-totals-grid">
                            <div class="uq-total-card">
                                <label><i class="fas fa-ship"></i> Shipping Line Total (INR)</label>
                                <div class="amount" id="uqFinalLineTotal" style="color:#2563eb">₹0</div>
                            </div>
                            <div class="uq-total-card">
                                <label><i class="fas fa-plane"></i> Client Rate Total (INR)</label>
                                <div class="amount" id="uqFinalClientTotal" style="color:#374151">₹0</div>
                            </div>
                            <div class="uq-total-card" id="uqFinalOverheadLineCard" hidden>
                                <label><i class="fas fa-coins"></i> + Overheads (line side)</label>
                                <div class="amount" id="uqFinalOverheadLineTotal" style="color:#0d9488">₹0</div>
                            </div>
                            <div class="uq-total-card" id="uqFinalOverheadClientCard" hidden>
                                <label><i class="fas fa-coins"></i> Overheads (client side)</label>
                                <div class="amount" id="uqFinalOverheadClientTotal" style="color:#b45309;font-size:18px">₹0</div>
                            </div>
                            <div class="uq-total-card highlight">
                                <label><i class="fas fa-money-bill-wave"></i> Final Quote Amount (incl. line overheads)</label>
                                <div class="amount" id="uqFinalQuoteAmount">₹0</div>
                            </div>
                        </div>
                        <div class="uq-overheads-section" id="uqOverheadsSection">
                            <div class="uq-overheads-head">
                                <div>
                                    <h3 class="uq-overheads-title"><i class="fas fa-coins"></i> Optional overheads</h3>
                                    <p class="uq-overheads-hint">Not included on tax invoices. Payment and payee details are completed in Finance.</p>
                                </div>
                                <button type="button" class="btn btn-secondary uq-overheads-add" onclick="addUqPlannedOverheadRow()">
                                    <i class="fas fa-plus"></i> Add overhead
                                </button>
                            </div>
                            <div id="uqPlannedOverheadsEmpty" class="uq-overheads-empty">No optional overheads added.</div>
                            <datalist id="uqOverheadNamesList"></datalist>
                            <div id="uqPlannedOverheadsList" class="uq-overheads-list"></div>
                        </div>
                    </section>
                </div>
            </div>
            <div class="update-quote-footer">
                <button type="button" class="btn btn-secondary" onclick="closeUpdateQuoteModal()">Cancel</button>
                <button type="button" class="btn btn-primary" id="uqSaveBtn" onclick="saveFinalQuoteRevision()"
                    style="background:#059669;border:none;">
                    <i class="fas fa-save"></i> Save Final Quote
                </button>
            </div>
        </div>
    `;
    document.body.appendChild(overlay);
    bindUqOverheadInputListeners();
}

function notifyTrackingIframeFinalQuoteSaved(finalQuote) {
    try {
        const iframe = document.getElementById('actionModalBody')
            ?.querySelector('.action-modal-iframe, iframe[src*="upload-track"]');
        iframe?.contentWindow?.postMessage({ type: 'final-quote-saved', finalQuote }, '*');
    } catch (_) { /* ignore */ }
}

/** Client ROE: copy shipping-line Ex. Rate when Cl. Ex. is missing or placeholder 1 on non-INR. */
function resolveUqClientExRate(currency, exchangeRate, vendorExchangeRate) {
    const curr = String(currency || 'INR').toUpperCase();
    if (curr === 'INR') return 1;
    const lineEx = formatUqExRate(exchangeRate ?? 1);
    if (vendorExchangeRate == null || vendorExchangeRate === '') return lineEx;
    const vex = formatUqExRate(vendorExchangeRate);
    if (vex <= 0) return lineEx;
    if (vex === 1 && lineEx !== 1) return lineEx;
    return vex;
}

function calcChargeInr(ch) {
    const qty = parseFloat(ch.quantity ?? ch.qty) || 0;
    const rate = parseFloat(ch.rate) || 0;
    const ex = parseFloat(ch.exchange_rate ?? ch.ex) || 1;
    const curr = String(ch.currency ?? ch.curr ?? 'INR').toUpperCase();
    const tot = qty * rate;
    return curr !== 'INR' ? tot * ex : tot;
}

function calcClientInr(ch) {
    const qty = parseFloat(ch.quantity ?? ch.qty) || 0;
    const curr = String(ch.currency ?? ch.curr ?? 'INR').toUpperCase();
    const vendorEx = resolveUqClientExRate(
        curr,
        ch.exchange_rate ?? ch.ex,
        ch.vendor_exchange_rate
    );
    const vendor = ch.vendor_rate != null && ch.vendor_rate !== ''
        ? (parseFloat(ch.vendor_rate) || 0)
        : (parseFloat(ch.rate) || 0);
    const tot = qty * vendor;
    return curr !== 'INR' ? tot * vendorEx : tot;
}

function sumContainersInr(containers, useClient = false) {
    let total = 0;
    (containers || []).forEach((c) => {
        (c.charges || []).forEach((ch) => {
            if ((ch.account_type || ch.account) !== 'On Your Account') return;
            total += useClient ? calcClientInr(ch) : calcChargeInr(ch);
        });
    });
    return Math.round(total);
}

function mapApiQuoteToContainers(quote) {
    if (!quote?.containers) return [];
    return [...quote.containers]
        .sort((a, b) => (a.container_sequence ?? 0) - (b.container_sequence ?? 0))
        .map((c) => ({
            container_type: c.container_type,
            charges: [...(c.charges || [])]
                .sort((a, b) => (a.charge_sequence ?? 0) - (b.charge_sequence ?? 0))
                .map((ch) => {
                    const currency = ch.currency || 'USD';
                    const exchangeRate = formatUqExRate(ch.exchange_rate ?? 1);
                    return {
                        charge_description: ch.charge_description,
                        account_type: ch.account_type || 'On Your Account',
                        currency,
                        charged_on: ch.charged_on || 'Per Container',
                        quantity: ch.quantity ?? 1,
                        rate: ch.rate ?? 0,
                        exchange_rate: exchangeRate,
                        vendor_rate: ch.vendor_rate != null ? ch.vendor_rate : ch.rate ?? 0,
                        vendor_exchange_rate: resolveUqClientExRate(
                            currency,
                            exchangeRate,
                            ch.vendor_exchange_rate
                        ),
                        hsn_sac: typeof resolveHsnSac === 'function'
                            ? resolveHsnSac(ch.charge_description, ch.hsn_sac)
                            : (ch.hsn_sac || ''),
                    };
                }),
        }));
}

function mapSnapshotContainersToEditable(snapshot) {
    return (snapshot?.containers || []).map((c) => ({
        container_type: c.container_type,
        charges: (c.charges || []).map((ch) => {
            const currency = ch.currency || 'USD';
            const exchangeRate = formatUqExRate(ch.exchange_rate ?? 1);
            return {
                charge_description: ch.charge_description || '',
                account_type: ch.account_type || 'On Your Account',
                currency,
                charged_on: ch.charged_on || 'Per Container',
                quantity: ch.quantity ?? 1,
                rate: ch.rate ?? 0,
                exchange_rate: exchangeRate,
                vendor_rate: ch.vendor_rate != null ? ch.vendor_rate : ch.rate ?? 0,
                vendor_exchange_rate: resolveUqClientExRate(
                    currency,
                    exchangeRate,
                    ch.vendor_exchange_rate
                ),
                hsn_sac: typeof resolveHsnSac === 'function'
                    ? resolveHsnSac(ch.charge_description, ch.hsn_sac)
                    : (ch.hsn_sac || ''),
            };
        }),
    }));
}

function parseSnapshotInr(snapshot) {
    if (!snapshot) return null;
    try {
        const s = typeof snapshot === 'string' ? JSON.parse(snapshot) : snapshot;
        const val = s.final_quote_inr ?? s.total_origin_charges_inr;
        return val != null ? Math.round(val) : null;
    } catch (_) {
        return null;
    }
}

function mapSnapshotContainers(snapshot) {
    return mapSnapshotContainersToEditable(snapshot);
}

function renderInitialTable(containers) {
    const host = document.getElementById('uqInitialTables');
    if (!host) return;
    if (!containers.length) {
        host.innerHTML = '<p class="cell-muted" style="padding:12px;">No initial quote snapshot available.</p>';
        return;
    }
    host.innerHTML = containers.map((c, idx) => `
        <div class="uq-container-card readonly">
            <div class="uq-container-head">Group ${idx + 1} · ${escapeHtml(c.container_type || '—')}</div>
            <table class="uq-charges-table readonly">
                <thead>
                    <tr>
                        <th>Charge Name</th>
                        <th>Account</th>
                        <th>Curr</th>
                        <th>Charged On</th>
                        <th>Qty</th>
                        <th>Rate</th>
                        <th>Ex. Rate</th>
                        <th style="text-align:right">Shipping Line (INR)</th>
                        <th style="text-align:right">Client Rate</th>
                        <th title="Client exchange rate">Cl. Ex.</th>
                        <th style="text-align:right">Client (INR)</th>
                        <th>HSN/SAC</th>
                    </tr>
                </thead>
                <tbody>
                    ${(c.charges || []).map((ch) => `
                        <tr>
                            <td>${escapeHtml(ch.charge_description || '')}</td>
                            <td>${escapeHtml(ch.account_type || '')}</td>
                            <td>${escapeHtml(ch.currency || '')}</td>
                            <td>${escapeHtml(ch.charged_on || '')}</td>
                            <td>${ch.quantity ?? ''}</td>
                            <td>${ch.rate ?? ''}</td>
                            <td>${displayUqExRate(ch.exchange_rate ?? 1)}</td>
                            <td class="inr-cell">₹${Math.round(calcChargeInr(ch)).toLocaleString()}</td>
                            <td>${ch.vendor_rate ?? ch.rate ?? ''}</td>
                            <td>${displayUqExRate(resolveUqClientExRate(ch.currency, ch.exchange_rate, ch.vendor_exchange_rate))}</td>
                            <td class="inr-cell" style="color:#374151">₹${Math.round(calcClientInr(ch)).toLocaleString()}</td>
                            <td>${escapeHtml(
                                typeof resolveHsnSac === 'function'
                                    ? resolveHsnSac(ch.charge_description, ch.hsn_sac)
                                    : (ch.hsn_sac || '—')
                            )}</td>
                        </tr>
                    `).join('')}
                </tbody>
            </table>
        </div>
    `).join('');
}

function renderFinalTables() {
    const host = document.getElementById('uqFinalTables');
    if (!host) return;
    const defaultQty = getUqContainerCount();

    host.innerHTML = uqState.finalContainers.map((c, cIdx) => `
        <div class="uq-container-card" data-container-idx="${cIdx}">
            <div class="uq-container-head">
                <span>Group ${cIdx + 1}</span>
                <select class="uq-c-type" data-cidx="${cIdx}" title="Container type">
                    ${(CONFIG.containerTypes || []).map((t) =>
                        `<option value="${escapeHtml(t)}" ${t === c.container_type ? 'selected' : ''}>${escapeHtml(t)}</option>`
                    ).join('')}
                </select>
            </div>
            <div class="uq-table-wrap">
            <table class="uq-charges-table uq-charges-table--editable">
                <colgroup>
                    <col class="col-desc">
                    <col class="col-account">
                    <col class="col-curr">
                    <col class="col-on">
                    <col class="col-qty">
                    <col class="col-rate">
                    <col class="col-ex">
                    <col class="col-sl-inr">
                    <col class="col-client-rate">
                    <col class="col-client-ex">
                    <col class="col-client-inr">
                    <col class="col-hsn">
                    <col class="col-actions">
                </colgroup>
                <thead>
                    <tr>
                        <th>Charge Name</th>
                        <th>Account</th>
                        <th>Curr</th>
                        <th>Charged On</th>
                        <th>Qty</th>
                        <th>Rate</th>
                        <th>Ex. Rate</th>
                        <th style="text-align:right">Shipping Line (INR)</th>
                        <th style="text-align:right">Client Rate</th>
                        <th title="Client exchange rate">Cl. Ex.</th>
                        <th style="text-align:right">Client (INR)</th>
                        <th title="HSN/SAC on printed invoice">HSN/SAC</th>
                        <th></th>
                    </tr>
                </thead>
                <tbody data-cidx="${cIdx}">
                    ${(c.charges || []).map((ch, rIdx) => renderFinalRow(ch, cIdx, rIdx, defaultQty)).join('')}
                </tbody>
            </table>
            </div>
            <button type="button" class="uq-add-charge" data-cidx="${cIdx}"><i class="fas fa-plus-circle"></i> Add Charge Item</button>
        </div>
    `).join('');

    host.querySelectorAll('.uq-c-type').forEach((sel) => {
        sel.addEventListener('change', (e) => {
            const idx = parseInt(e.target.dataset.cidx, 10);
            uqState.finalContainers[idx].container_type = e.target.value;
        });
    });

    host.querySelectorAll('.uq-add-charge').forEach((btn) => {
        btn.addEventListener('click', () => {
            const idx = parseInt(btn.dataset.cidx, 10);
            uqState.finalContainers[idx].charges.push({
                charge_description: '',
                account_type: 'On Your Account',
                currency: 'USD',
                charged_on: 'Per Container',
                quantity: defaultQty,
                rate: 0,
                exchange_rate: getUqExchangeRate('USD'),
                vendor_rate: 0,
                vendor_exchange_rate: getUqExchangeRate('USD'),
                hsn_sac: typeof suggestHsnSacFromDescription === 'function'
                    ? suggestHsnSacFromDescription('')
                    : '996511',
            });
            renderFinalTables();
            updateFinalTotals();
        });
    });

    bindFinalRowEvents(host);
    updateFinalTotals();
}

function renderFinalRow(ch, cIdx, rIdx, defaultQty) {
    const on = ch.charged_on || 'Per Container';
    const qty = on === 'Per BL' ? 1 : (ch.quantity ?? defaultQty);
    const curr = String(ch.currency || 'USD').toUpperCase();
    const ex = formatUqExRate(ch.exchange_rate || getUqExchangeRate(ch.currency));
    const vendorEx = resolveUqClientExRate(curr, ex, ch.vendor_exchange_rate);
    const inr = calcChargeInr({ ...ch, quantity: qty, exchange_rate: ex });
    const clientInr = calcClientInr({ ...ch, quantity: qty, exchange_rate: ex, vendor_exchange_rate: vendorEx });
    const exReadonly = curr === 'INR';
    const hsnVal = typeof resolveHsnSac === 'function'
        ? resolveHsnSac(ch.charge_description, ch.hsn_sac)
        : (ch.hsn_sac || '');
    return `
        <tr data-cidx="${cIdx}" data-ridx="${rIdx}">
            <td><input type="text" class="uq-desc" value="${escapeHtml(ch.charge_description || '')}"></td>
            <td>
                <select class="uq-account" title="${escapeHtml(ch.account_type || 'On Your Account')}">
                    <option value="On Your Account" ${ch.account_type === 'On Your Account' ? 'selected' : ''}>On Your Account</option>
                    <option value="Consignee Account" ${ch.account_type === 'Consignee Account' ? 'selected' : ''}>Consignee Account</option>
                </select>
            </td>
            <td>
                <select class="uq-curr" title="${escapeHtml(ch.currency || 'USD')}">
                    ${getUqChargeCurrencies().map(c => `<option value="${c}" ${ch.currency === c ? 'selected' : ''}>${c}</option>`).join('')}
                </select>
            </td>
            <td>
                <select class="uq-on" title="${escapeHtml(on)}">
                    <option value="Per BL" ${on === 'Per BL' ? 'selected' : ''}>Per BL</option>
                    <option value="Per Container" ${on === 'Per Container' ? 'selected' : ''}>Per Container</option>
                </select>
            </td>
            <td><input type="number" class="uq-qty" value="${qty}" min="0" ${on === 'Per BL' ? 'readonly' : ''}></td>
            <td><input type="number" class="uq-rate" value="${ch.rate ?? ''}" min="0" step="any"></td>
            <td><input type="number" class="uq-ex" value="${displayUqExRate(ex)}" min="0" step="0.01" ${exReadonly ? 'readonly' : ''}></td>
            <td class="inr-cell uq-line-inr">₹${Math.round(inr).toLocaleString()}</td>
            <td><input type="number" class="uq-vendor" value="${ch.vendor_rate ?? ch.rate ?? ''}" min="0" step="any"></td>
            <td><input type="number" class="uq-vendor-ex" value="${displayUqExRate(vendorEx)}" min="0" step="0.01" ${exReadonly ? 'readonly' : ''}></td>
            <td class="inr-cell uq-client-inr" style="color:#374151">₹${Math.round(clientInr).toLocaleString()}</td>
            <td>
                <input type="text" class="uq-hsn" value="${escapeHtml(hsnVal)}" placeholder="996511"
                    inputmode="numeric" maxlength="8" aria-label="HSN or SAC code">
            </td>
            <td>
                <button type="button" class="btn-icon-overlay uq-remove-row" title="Remove charge" style="position:static;">
                    <i class="fas fa-trash"></i>
                </button>
            </td>
        </tr>
    `;
}

function bindFinalRowEvents(host) {
    host.querySelectorAll('tbody tr').forEach((row) => {
        const sync = () => {
            syncRowToState(row);
            updateRowInr(row);
            updateFinalTotals();
        };
        row.querySelectorAll('input, select').forEach((el) => {
            if (el.classList.contains('uq-ex')) return;
            el.addEventListener('input', sync);
            el.addEventListener('change', sync);
        });
        // Keep Cl. Ex. in sync with shipping-line Ex. Rate when Ex. Rate is edited.
        row.querySelector('.uq-ex')?.addEventListener('input', (e) => {
            const vendorExEl = row.querySelector('.uq-vendor-ex');
            if (vendorExEl && !vendorExEl.readOnly) {
                vendorExEl.value = displayUqExRate(e.target.value);
            }
            sync();
        });
        row.querySelector('.uq-ex')?.addEventListener('change', sync);
        row.querySelector('.uq-on')?.addEventListener('change', (e) => {
            e.target.title = e.target.value;
            const qtyEl = row.querySelector('.uq-qty');
            if (e.target.value === 'Per BL') {
                qtyEl.value = 1;
                qtyEl.readOnly = true;
            } else {
                qtyEl.readOnly = false;
                if (!qtyEl.value || qtyEl.value === '1') {
                    qtyEl.value = getUqContainerCount();
                }
            }
            sync();
        });
        row.querySelector('.uq-curr')?.addEventListener('change', (e) => {
            e.target.title = e.target.value;
            const nextEx = getUqExchangeRate(e.target.value);
            const exEl = row.querySelector('.uq-ex');
            const vendorExEl = row.querySelector('.uq-vendor-ex');
            const isInr = e.target.value === 'INR';
            if (exEl) {
                exEl.value = displayUqExRate(nextEx);
                exEl.readOnly = isInr;
            }
            if (vendorExEl) {
                vendorExEl.value = displayUqExRate(nextEx);
                vendorExEl.readOnly = isInr;
            }
            sync();
        });
        row.querySelector('.uq-remove-row')?.addEventListener('click', () => {
            const cIdx = parseInt(row.dataset.cidx, 10);
            const rIdx = parseInt(row.dataset.ridx, 10);
            uqState.finalContainers[cIdx].charges.splice(rIdx, 1);
            renderFinalTables();
        });
        row.querySelector('.uq-desc')?.addEventListener('change', () => {
            const hsnEl = row.querySelector('.uq-hsn');
            if (!hsnEl || String(hsnEl.value || '').trim()) return;
            const desc = row.querySelector('.uq-desc')?.value || '';
            if (typeof resolveHsnSac === 'function') {
                hsnEl.value = resolveHsnSac(desc, '');
            }
            sync();
        });
    });
}

function syncRowToState(row) {
    const cIdx = parseInt(row.dataset.cidx, 10);
    const rIdx = parseInt(row.dataset.ridx, 10);
    const ch = uqState.finalContainers[cIdx].charges[rIdx];
    if (!ch) return;
    ch.charge_description = row.querySelector('.uq-desc')?.value || '';
    ch.account_type = row.querySelector('.uq-account')?.value || 'On Your Account';
    ch.currency = row.querySelector('.uq-curr')?.value || 'USD';
    ch.charged_on = row.querySelector('.uq-on')?.value || 'Per Container';
    ch.quantity = parseFloat(row.querySelector('.uq-qty')?.value) || 0;
    ch.rate = parseFloat(row.querySelector('.uq-rate')?.value) || 0;
    ch.exchange_rate = formatUqExRate(row.querySelector('.uq-ex')?.value);
    ch.vendor_rate = parseFloat(row.querySelector('.uq-vendor')?.value) || 0;
    ch.vendor_exchange_rate = formatUqExRate(row.querySelector('.uq-vendor-ex')?.value);
    ch.hsn_sac = (row.querySelector('.uq-hsn')?.value || '').trim();
}

function updateRowInr(row) {
    syncRowToState(row);
    const cIdx = parseInt(row.dataset.cidx, 10);
    const rIdx = parseInt(row.dataset.ridx, 10);
    const ch = uqState.finalContainers[cIdx].charges[rIdx];
    const lineCell = row.querySelector('.uq-line-inr');
    const clientCell = row.querySelector('.uq-client-inr');
    if (lineCell) lineCell.textContent = '₹' + Math.round(calcChargeInr(ch)).toLocaleString();
    if (clientCell) clientCell.textContent = '₹' + Math.round(calcClientInr(ch)).toLocaleString();
}

function updateInitialTotals(containers) {
    const line = sumContainersInr(containers, false);
    const client = sumContainersInr(containers, true);
    const set = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = '₹' + val.toLocaleString();
    };
    set('uqInitialLineTotal', line);
    set('uqInitialClientTotal', client);
    set('uqInitialTotal', line);
}

function readPlannedOverheadRowsFromDom() {
    const listEl = document.getElementById('uqPlannedOverheadsList');
    if (!listEl) return uqState.plannedOverheads || [];
    const rows = [];
    listEl.querySelectorAll('.uq-overhead-card').forEach((rowEl) => {
        const overheadName = (rowEl.querySelector('.uq-oh-name')?.value || '').trim();
        const amount = parseFloat(rowEl.querySelector('.uq-oh-amount')?.value);
        if (!overheadName || !Number.isFinite(amount) || amount <= 0) return;
        rows.push({
            overhead_name: overheadName,
            amount,
            currency: rowEl.querySelector('.uq-oh-currency')?.value || 'INR',
            cost_impact: rowEl.querySelector('.uq-oh-side')?.value || 'add_to_shipping_line',
        });
    });
    return rows;
}

let uqOverheadListenersBound = false;

function bindUqOverheadInputListeners() {
    if (uqOverheadListenersBound) return;
    const listEl = document.getElementById('uqPlannedOverheadsList');
    if (!listEl) return;
    uqOverheadListenersBound = true;
    listEl.addEventListener('input', () => updateFinalTotals());
    listEl.addEventListener('change', () => updateFinalTotals());
}

function updateFinalTotals() {
    const line = sumContainersInr(uqState.finalContainers, false);
    const client = sumContainersInr(uqState.finalContainers, true);
    const initialContainers = uqState.initialQuote
        ? mapApiQuoteToContainers(uqState.initialQuote)
        : [];
    updateInitialTotals(initialContainers);

    const overheadRows = readPlannedOverheadRowsFromDom();
    const { lineSide, clientSide } = typeof sumPlannedOverheads === 'function'
        ? sumPlannedOverheads(overheadRows, uqState.finalContainers)
        : { lineSide: 0, clientSide: 0 };
    const finalWithOverheads = line + (lineSide || 0);

    const set = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = '₹' + val.toLocaleString();
    };
    const toggleCard = (id, show) => {
        const el = document.getElementById(id);
        if (el) el.hidden = !show;
    };

    set('uqFinalLineTotal', line);
    set('uqFinalClientTotal', client);
    set('uqFinalQuoteAmount', finalWithOverheads);
    toggleCard('uqFinalOverheadLineCard', lineSide > 0);
    toggleCard('uqFinalOverheadClientCard', clientSide > 0);
    if (lineSide > 0) set('uqFinalOverheadLineTotal', lineSide);
    if (clientSide > 0) set('uqFinalOverheadClientTotal', clientSide);
}

function syncAllFinalRowsFromDom() {
    document.querySelectorAll('#uqFinalTables tbody tr').forEach(syncRowToState);
}

function renderUqOverheadNameDatalist() {
    const dl = document.getElementById('uqOverheadNamesList');
    if (!dl) return;
    const seen = new Set();
    const names = [];
    uqState.overheadCatalog.forEach((o) => {
        const n = (o.overhead_name || '').trim();
        if (!n || seen.has(n.toLowerCase())) return;
        seen.add(n.toLowerCase());
        names.push(n);
    });
    dl.innerHTML = names.map((n) => `<option value="${escapeUqAttr(n)}"></option>`).join('');
}

function escapeUqAttr(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function mapPlannedOverheadsFromApi(rows) {
    return (rows || []).map((r) => ({
        id: r.id,
        overhead_id: r.overhead_id,
        overhead_name: r.overhead_name,
        cost_impact: r.cost_impact || 'add_to_shipping_line',
        pay_to_type: r.pay_to_type || 'payee',
        payee_id: r.payee_id || null,
        payee_name: r.payee_name || '',
        pay_to_name: r.pay_to_name || '',
        amount: r.amount,
        currency: r.currency || 'INR',
        description: r.description || '',
        new_payee: null,
    }));
}

function uqPayeeOptionsHtml(selectedId) {
    const verified = uqState.payeeCatalog.filter(p => (p.status || '').toLowerCase() === 'verified');
    const list = verified.length ? verified : uqState.payeeCatalog;
    let html = '<option value="">Select payee…</option>';
    list.forEach((p) => {
        const sel = String(p.id) === String(selectedId) ? ' selected' : '';
        html += `<option value="${p.id}"${sel}>${escapeUqAttr(p.payee_name)}</option>`;
    });
    const newSel = String(selectedId) === '__new__' ? ' selected' : '';
    html += `<option value="__new__"${newSel}>➕ Add new payee…</option>`;
    return html;
}

function onUqOhPayToChange(selectEl) {
    const row = selectEl.closest('.uq-overhead-card');
    if (!row) return;
    const type = selectEl.value;
    const payeeWrap = row.querySelector('.uq-oh-payee-wrap');
    const shipWrap = row.querySelector('.uq-oh-ship-wrap');
    if (payeeWrap) payeeWrap.style.display = type === 'payee' ? '' : 'none';
    if (shipWrap) shipWrap.style.display = type === 'shipping_line' ? '' : 'none';
}

function onUqOhPayeeChange(selectEl) {
    const row = selectEl.closest('.uq-overhead-card');
    if (!row) return;
    const box = row.querySelector('.uq-oh-new-payee');
    if (box) box.style.display = selectEl.value === '__new__' ? 'block' : 'none';
}

function renderUqPlannedOverheads() {
    const listEl = document.getElementById('uqPlannedOverheadsList');
    const emptyEl = document.getElementById('uqPlannedOverheadsEmpty');
    if (!listEl) return;

    const rows = uqState.plannedOverheads || [];
    if (emptyEl) emptyEl.style.display = rows.length ? 'none' : 'block';

    if (!rows.length) {
        listEl.innerHTML = '';
        renderUqOverheadNameDatalist();
        return;
    }

    renderUqOverheadNameDatalist();
    const currencies = getUqChargeCurrencies();
    listEl.innerHTML = rows.map((row, idx) => {
        const currOpts = currencies.map(c =>
            `<option value="${c}"${String(row.currency).toUpperCase() === c ? ' selected' : ''}>${c}</option>`
        ).join('');
        const lineSel = row.cost_impact === 'add_to_shipping_line' ? ' selected' : '';
        const clientSel = row.cost_impact === 'deduct_from_client' ? ' selected' : '';
        const payTo = row.pay_to_type || 'payee';
        const payeeSel = payTo === 'payee' ? ' selected' : '';
        const shipSel = payTo === 'shipping_line' ? ' selected' : '';
        const shipVal = escapeUqAttr(row.pay_to_name || uqState.shippingLineName || '');
        const payeeSelVal = row.new_payee ? '__new__' : (row.payee_id || '');
        const np = row.new_payee || {};
        return `
            <div class="uq-overhead-card" data-oh-idx="${idx}">
                <div class="uq-overhead-row uq-overhead-row-main">
                    <input type="text" class="uq-oh-name" list="uqOverheadNamesList" placeholder="Overhead name" value="${escapeUqAttr(row.overhead_name || '')}" aria-label="Overhead name" autocomplete="off">
                    <select class="uq-oh-side" aria-label="Cost side">
                        <option value="add_to_shipping_line"${lineSel}>Line side cost</option>
                        <option value="deduct_from_client"${clientSel}>Client side</option>
                    </select>
                    <input type="number" class="uq-oh-amount" step="0.01" min="0" placeholder="Amount" value="${row.amount != null ? row.amount : ''}" aria-label="Amount">
                    <select class="uq-oh-currency" aria-label="Currency">${currOpts}</select>
                    <input type="text" class="uq-oh-desc" placeholder="Note (optional)" value="${escapeUqAttr(row.description || '')}" aria-label="Description">
                    <button type="button" class="uq-oh-remove" title="Remove" onclick="removeUqPlannedOverheadRow(${idx})" aria-label="Remove overhead">
                        <i class="fas fa-trash"></i>
                    </button>
                </div>
                <div class="uq-overhead-row uq-overhead-row-pay">
                    <label class="uq-oh-label">Pay to</label>
                    <select class="uq-oh-pay-to" onchange="onUqOhPayToChange(this)" aria-label="Pay to type">
                        <option value="payee"${payeeSel}>Payee</option>
                        <option value="shipping_line"${shipSel}>Shipping line</option>
                    </select>
                    <div class="uq-oh-payee-wrap" style="display:${payTo === 'payee' ? '' : 'none'};">
                        <select class="uq-oh-payee" onchange="onUqOhPayeeChange(this)" aria-label="Payee">${uqPayeeOptionsHtml(payeeSelVal === '__new__' ? '' : payeeSelVal)}</select>
                    </div>
                    <div class="uq-oh-ship-wrap" style="display:${payTo === 'shipping_line' ? '' : 'none'};">
                        <input type="text" class="uq-oh-ship-name" placeholder="Shipping line name" value="${shipVal}" aria-label="Shipping line name">
                    </div>
                </div>
                <div class="uq-oh-new-payee" style="display:${payeeSelVal === '__new__' && payTo === 'payee' ? 'block' : 'none'};">
                    <p class="uq-oh-new-title"><i class="fas fa-user-plus"></i> New payee (pending verification)</p>
                    <div class="uq-oh-new-grid">
                        <input type="text" class="uq-np-name" placeholder="Payee name *" value="${escapeUqAttr(np.payee_name || '')}">
                        <input type="text" class="uq-np-contact" placeholder="Contact" value="${escapeUqAttr(np.contact_number || '')}">
                        <input type="text" class="uq-np-account" placeholder="Account no." value="${escapeUqAttr(np.account_number || '')}">
                        <input type="text" class="uq-np-ifsc" placeholder="IFSC" value="${escapeUqAttr(np.ifsc_code || '')}">
                        <input type="text" class="uq-np-bank" placeholder="Bank" value="${escapeUqAttr(np.bank || '')}">
                        <input type="text" class="uq-np-gst" placeholder="GSTIN" value="${escapeUqAttr(np.gst_number || '')}">
                    </div>
                </div>
            </div>`;
    }).join('');
    updateFinalTotals();
}

function addUqPlannedOverheadRow() {
    uqState.plannedOverheads.push({
        id: null,
        overhead_id: null,
        overhead_name: '',
        cost_impact: 'add_to_shipping_line',
        pay_to_type: 'payee',
        payee_id: null,
        pay_to_name: uqState.shippingLineName || '',
        amount: '',
        currency: 'INR',
        description: '',
        new_payee: null,
    });
    renderUqPlannedOverheads();
}

function removeUqPlannedOverheadRow(idx) {
    uqState.plannedOverheads.splice(idx, 1);
    renderUqPlannedOverheads();
}

function syncPlannedOverheadsFromDom() {
    const listEl = document.getElementById('uqPlannedOverheadsList');
    if (!listEl) return;
    const next = [];
    listEl.querySelectorAll('.uq-overhead-card').forEach((rowEl, idx) => {
        const prev = uqState.plannedOverheads[idx] || {};
        const overheadName = (rowEl.querySelector('.uq-oh-name')?.value || '').trim();
        const amount = parseFloat(rowEl.querySelector('.uq-oh-amount')?.value);
        if (!overheadName || !Number.isFinite(amount) || amount <= 0) return;
        const payToType = rowEl.querySelector('.uq-oh-pay-to')?.value || 'payee';
        const entry = {
            id: prev.id || null,
            overhead_name: overheadName,
            cost_impact: rowEl.querySelector('.uq-oh-side')?.value || 'add_to_shipping_line',
            pay_to_type: payToType,
            amount,
            currency: rowEl.querySelector('.uq-oh-currency')?.value || 'INR',
            description: (rowEl.querySelector('.uq-oh-desc')?.value || '').trim(),
        };
        if (payToType === 'shipping_line') {
            entry.pay_to_name = (rowEl.querySelector('.uq-oh-ship-name')?.value || '').trim();
        } else {
            const payeeSel = rowEl.querySelector('.uq-oh-payee')?.value;
            if (payeeSel === '__new__') {
                const npName = (rowEl.querySelector('.uq-np-name')?.value || '').trim();
                if (npName) {
                    entry.new_payee = {
                        payee_name: npName,
                        contact_number: (rowEl.querySelector('.uq-np-contact')?.value || '').trim() || undefined,
                        account_number: (rowEl.querySelector('.uq-np-account')?.value || '').trim() || undefined,
                        ifsc_code: (rowEl.querySelector('.uq-np-ifsc')?.value || '').trim() || undefined,
                        bank: (rowEl.querySelector('.uq-np-bank')?.value || '').trim() || undefined,
                        gst_number: (rowEl.querySelector('.uq-np-gst')?.value || '').trim() || undefined,
                    };
                }
            } else if (payeeSel) {
                entry.payee_id = parseInt(payeeSel, 10);
            }
        }
        next.push(entry);
    });
    uqState.plannedOverheads = next;
}

async function fetchOverheadCatalogForUq() {
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/overheads/`);
        if (res.ok) {
            uqState.overheadCatalog = await res.json();
        }
    } catch (_) {
        uqState.overheadCatalog = [];
    }
}

async function fetchPayeeCatalogForUq() {
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/payees/`);
        if (res.ok) {
            uqState.payeeCatalog = await res.json();
        }
    } catch (_) {
        uqState.payeeCatalog = [];
    }
}

async function fetchExchangeRateForUq() {
    try {
        const res = await fetch(`${CONFIG.API_URL}/api/exchange-rate/rates`);
        if (res.ok) {
            const data = await res.json();
            if (data && !data.error) {
                Object.keys(data).forEach((key) => {
                    uqState.exchangeRates[key] = formatUqExRate(data[key]);
                });
            }
        }
    } catch (_) { /* keep default */ }
}

function getTrackingQuoteData() {
    return window.currentPricingData || (typeof currentPricingData !== 'undefined' ? currentPricingData : null);
}

function notifyParentUqModal(open) {
    /* Legacy — modal now opens in parent when embedded in the tracking drawer. */
}

async function openUpdateQuoteModalFromHost(payload) {
    const quote = payload?.quote;
    if (!quote?.id) return;
    await openUpdateQuoteModalInternal(quote, {
        containerCount: payload.containerCount,
        hostedInParent: true,
    });
}

async function openUpdateQuoteModal() {
    const quote = getTrackingQuoteData();
    if (!quote?.id) {
        showModal('No Quote', 'No accepted quote found for this shipment.', 'warning');
        return;
    }
    if (String(quote.status || '').toLowerCase() !== 'accepted') {
        showModal('Quote Not Confirmed', 'Confirm the quote in Quotes & Pricing before updating it here.', 'warning');
        return;
    }
    const siChecked = !!document.getElementById('status_si_submitted')?.checked;
    if (!siChecked) {
        showModal('SI Required', 'Upload SI and mark SI Submitted before updating the quote.', 'warning');
        return;
    }

    if (window.parent !== window) {
        window.parent.postMessage({
            type: 'open-update-quote',
            quote: { id: quote.id, status: quote.status },
            containerCount: typeof currentEnquiryData !== 'undefined' ? currentEnquiryData?.container_count : null,
        }, '*');
        return;
    }

    await openUpdateQuoteModalInternal(quote);
}

async function openUpdateQuoteModalInternal(quote, options = {}) {
    uqContext = {
        containerCount: options.containerCount ?? null,
        hostedInParent: !!options.hostedInParent,
    };

    ensureUpdateQuoteModalShell();

    const overlay = document.getElementById('updateQuoteModal');
    if (!overlay) return;

    overlay.style.display = 'flex';
    overlay.setAttribute('aria-hidden', 'false');
    document.body.classList.add('uq-modal-open');
    document.body.style.overflow = 'hidden';
    notifyParentUqModal(true);

    const loading = document.getElementById('uqModalLoading');
    const content = document.getElementById('uqModalContent');
    if (loading) loading.style.display = 'flex';
    if (content) content.style.display = 'none';

    try {
        await fetchExchangeRateForUq();

        const [initialRes, finalRes] = await Promise.all([
            fetch(`${CONFIG.API_URL}/api/quotes/${quote.id}/initial`),
            fetch(`${CONFIG.API_URL}/api/quotes/${quote.id}/final`),
            fetchOverheadCatalogForUq(),
            fetchPayeeCatalogForUq(),
        ]);

        if (!initialRes.ok) {
            const errBody = await initialRes.json().catch(() => ({}));
            throw new Error(errBody.detail || 'Failed to load initial quote');
        }

        const initialData = await initialRes.json();
        const initialQuote = initialData.quote || initialData;

        uqState.quoteId = initialQuote.id;
        uqState.initialQuote = initialQuote;
        uqState.shippingLineName = initialQuote.shipping_line || '';

        let finalQuote = null;
        if (finalRes.ok) {
            finalQuote = await finalRes.json();
            if (finalQuote?.shipping_line) {
                uqState.shippingLineName = finalQuote.shipping_line;
            }
            uqState.finalContainers = finalQuote
                ? mapApiQuoteToContainers(finalQuote)
                : mapApiQuoteToContainers(initialQuote);
            uqState.plannedOverheads = finalQuote
                ? mapPlannedOverheadsFromApi(finalQuote.planned_overheads)
                : [];
        } else {
            uqState.finalContainers = mapApiQuoteToContainers(initialQuote);
            uqState.plannedOverheads = [];
        }

        if (loading) loading.style.display = 'none';
        if (content) content.style.display = 'block';

        const initialContainers = mapApiQuoteToContainers(initialQuote);
        renderInitialTable(initialContainers);
        updateInitialTotals(initialContainers);
        renderFinalTables();
        renderUqPlannedOverheads();
        bindUqOverheadInputListeners();
        updateFinalTotals();
    } catch (err) {
        closeUpdateQuoteModal();
        showModal('Error', err.message || 'Could not load quote for update.', 'error');
    }
}

function closeUpdateQuoteModal() {
    const overlay = document.getElementById('updateQuoteModal');
    if (overlay) {
        overlay.style.display = 'none';
        overlay.setAttribute('aria-hidden', 'true');
    }
    document.body.classList.remove('uq-modal-open');
    document.body.style.overflow = '';
    notifyParentUqModal(false);
}

async function saveFinalQuoteRevision() {
    if (uqState.saving || !uqState.quoteId) return;

    showQuoteRemarksModal({
        title: 'Remarks for final quote update',
        confirmLabel: 'Save final quote',
        onConfirm: async (remarks) => {
            await persistFinalQuoteRevision(remarks);
        },
    });
}

async function persistFinalQuoteRevision(remarks) {
    if (uqState.saving || !uqState.quoteId) return;
    syncAllFinalRowsFromDom();
    syncPlannedOverheadsFromDom();

    const lineTotal = sumContainersInr(uqState.finalContainers, false);
    const payload = {
        total_origin_charges_inr: lineTotal,
        final_quote_inr: lineTotal,
        remarks_reason: remarks.remarks_reason,
        remarks_other: remarks.remarks_other,
        planned_overheads: uqState.plannedOverheads.map((r) => {
            const item = {
                ...(r.id ? { id: r.id } : {}),
                overhead_name: (r.overhead_name || '').trim(),
                cost_impact: r.cost_impact,
                pay_to_type: r.pay_to_type || 'payee',
                amount: r.amount,
                currency: r.currency || 'INR',
                description: r.description || null,
            };
            if (item.pay_to_type === 'shipping_line') {
                item.pay_to_name = r.pay_to_name || uqState.shippingLineName || null;
            } else if (r.new_payee) {
                item.new_payee = r.new_payee;
            } else if (r.payee_id) {
                item.payee_id = r.payee_id;
            }
            return item;
        }),
        containers: uqState.finalContainers.map((c) => ({
            container_type: c.container_type,
            charges: c.charges.map((ch) => ({
                charge_description: ch.charge_description,
                account_type: ch.account_type,
                currency: ch.currency,
                charged_on: ch.charged_on,
                quantity: ch.quantity,
                rate: ch.rate,
                exchange_rate: formatUqExRate(ch.exchange_rate),
                vendor_rate: ch.vendor_rate,
                vendor_exchange_rate: formatUqExRate(ch.vendor_exchange_rate),
                hsn_sac: (ch.hsn_sac || '').trim() || (
                    typeof resolveHsnSac === 'function'
                        ? resolveHsnSac(ch.charge_description, '')
                        : ''
                ),
            })),
        })),
    };

    const saveBtn = document.getElementById('uqSaveBtn');
    uqState.saving = true;
    if (saveBtn) {
        saveBtn.classList.add('is-loading');
        saveBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Saving…';
        saveBtn.disabled = true;
    }

    try {
        const token = localStorage.getItem('token') || '';
        const res = await fetch(`${CONFIG.API_URL}/api/quotes/${uqState.quoteId}/final-revision`, {
            method: 'PUT',
            headers: {
                'Content-Type': 'application/json',
                ...(token ? { Authorization: `Bearer ${token}` } : {}),
            },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || 'Save failed');
        }
        const saved = await res.json();
        if (saved?.enquiry_id && typeof CONFIG !== 'undefined' && CONFIG.API_URL) {
            fetch(`${CONFIG.API_URL}/api/enquiry/${saved.enquiry_id}/sync-economics`, {
                method: 'POST',
                headers: apiAuthHeaders(),
            }).catch(() => {});
        }
        if (typeof fetchDashboardAnalytics === 'function') {
            fetchDashboardAnalytics();
        }
        if (typeof window.onFinalQuoteSaved === 'function') {
            window.onFinalQuoteSaved(saved);
        }
        if (uqContext.hostedInParent) {
            notifyTrackingIframeFinalQuoteSaved(saved);
        }
        closeUpdateQuoteModal();
        showModal('Saved', 'Final quote updated successfully.', 'success');
    } catch (err) {
        // Propagate so the remarks modal can show the error without closing.
        throw err;
    } finally {
        uqState.saving = false;
        if (saveBtn) {
            saveBtn.classList.remove('is-loading');
            saveBtn.innerHTML = '<i class="fas fa-save"></i> Save Final Quote';
            saveBtn.disabled = false;
        }
    }
}

function updateUpdateQuoteRowVisibility() {
    const row = document.getElementById('row_update_quote');
    if (!row) return;
    const siChecked = !!document.getElementById('status_si_submitted')?.checked;
    const quote = getTrackingQuoteData();
    const hasQuote = !!(quote?.id && String(quote.status || '').toLowerCase() === 'accepted');
    row.style.display = siChecked && hasQuote ? 'table-row' : 'none';
}

window.openUpdateQuoteModal = openUpdateQuoteModal;
window.openUpdateQuoteModalFromHost = openUpdateQuoteModalFromHost;
window.closeUpdateQuoteModal = closeUpdateQuoteModal;
window.saveFinalQuoteRevision = saveFinalQuoteRevision;
window.addUqPlannedOverheadRow = addUqPlannedOverheadRow;
window.removeUqPlannedOverheadRow = removeUqPlannedOverheadRow;
window.onUqOhPayToChange = onUqOhPayToChange;
window.onUqOhPayeeChange = onUqOhPayeeChange;
