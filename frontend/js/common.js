// ==========================================
// Authentication & Security
// ==========================================
if (localStorage.getItem('isLoggedIn') !== 'true' && !window.location.pathname.includes('/login')) {
    window.location.href = '/login';
}

function handleLogout() {
    localStorage.removeItem('isLoggedIn');
    localStorage.removeItem('user');
    localStorage.removeItem('token');
    window.location.href = '/login';
}

function escapeHtml(s) {
    if (s == null || s === '') return '';
    const d = document.createElement('div');
    d.textContent = String(s);
    return d.innerHTML;
}

function escapeAttr(s) {
    if (s == null) return '';
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/"/g, '&quot;')
        .replace(/</g, '&lt;');
}

/** Client payment received if a payment date exists (UTR/reference not required). */
function isInvoicePaymentReceived(inv) {
    if (!inv) return false;
    if (inv.payment_date) return true;
    return !!inv.is_paid;
}

function getAuthToken() {
    return localStorage.getItem('token') || '';
}

function apiAuthHeaders(extra) {
    const headers = extra ? Object.assign({}, extra) : {};
    const token = getAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    return headers;
}

function apiJsonHeaders() {
    return apiAuthHeaders({ 'Content-Type': 'application/json' });
}

function getSessionUsername() {
    const raw = localStorage.getItem('user') || '';
    try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object' && parsed.username) {
            return String(parsed.username);
        }
    } catch (_) { /* plain string username */ }
    return raw;
}

/** Rohit (admin) or Operations — may approve vendor shipping invoice. */
function canApproveVendorShippingInvoice() {
    const u = getSessionUsername().toLowerCase();
    return u === 'operations' || u === 'rohit' || u === 'admin';
}

function getConfigUsernameList(configKey) {
    if (!window.CONFIG || !CONFIG[configKey]) return [];
    let list = CONFIG[configKey];
    if (typeof list === 'string') {
        try {
            list = JSON.parse(list);
        } catch (_) {
            return [];
        }
    }
    return Array.isArray(list) ? list.map((u) => String(u).toLowerCase()) : [];
}

/** Nihal / Ajeet / Chandrashekhar — Finance → Create Invoice + Masters only. */
function isInvoiceBookerOnlyUser() {
    const u = getSessionUsername().toLowerCase();
    if (!u) return false;
    if (getConfigUsernameList('adminUsers').includes(u)) return false;
    return getConfigUsernameList('invoiceBookerUsers').includes(u);
}

function invoiceBookerAllowedHash(hash) {
    const h = String(hash || '').toLowerCase();
    if (h === '#finance-invoices') return true;
    if (h === '#finance' || h === '#finance-payments' || h === '#finance-received') return false;
    if (h === '#masters' || h.startsWith('#masters-')) return true;
    return false;
}

function applyInvoiceBookerNavRestrictions() {
    const hideNav = (id) => {
        const el = document.getElementById(id);
        if (el) el.style.display = 'none';
    };
    [
        'navGlobe',
        'navDashboard',
        'navInvoiceTracker',
        'navEnquiries',
        'navPricing',
        'navTracking',
        'navFinancePayments',
        'navFinanceReceived',
    ].forEach(hideNav);

    const settingsSub = document.getElementById('settingsSubnav');
    if (settingsSub) {
        settingsSub.querySelectorAll('a').forEach((a) => {
            const href = (a.getAttribute('href') || '').toLowerCase();
            if (href.includes('generate-hbl') || href.includes('hbl')) {
                a.closest('li')?.remove();
            }
        });
    }

    // Links to the hidden pages from inside the pages they may use.
    document.querySelectorAll(
        '#financeStatusSections [data-section="payments"], #financeStatusSections [data-section="received"], .master-hub-card[href="/generate-hbl"]'
    ).forEach((el) => { el.style.display = 'none'; });

    const brand = document.querySelector('.rail-brand');
    if (brand) brand.setAttribute('href', '#finance-invoices');

    const financeGroup = document.getElementById('financeRailGroup');
    if (financeGroup) financeGroup.classList.add('is-open');
}

function guardInvoiceBookerStandalonePages() {
    if (!isInvoiceBookerOnlyUser()) return;
    const path = (window.location.pathname || '').toLowerCase();
    if (path.includes('/login')) return;
    if (path.includes('create-invoice')) return;
    // Masters forms open in the drawer's iframe; redirecting there would close the drawer.
    if (window.self !== window.top && isEmbeddedDrawer()) return;
    const onAppShell = !!document.querySelector('.app-shell');
    if (onAppShell) return;
    window.location.replace('/#finance-invoices');
}

window.isInvoiceBookerOnlyUser = isInvoiceBookerOnlyUser;
window.invoiceBookerAllowedHash = invoiceBookerAllowedHash;
window.applyInvoiceBookerNavRestrictions = applyInvoiceBookerNavRestrictions;

function isShippingInvoiceApproved(status) {
    if (!status || !status.shipping_invoice) return false;
    return !!(status.shipping_invoice_approved || status.shipping_invoice_approved_at);
}

document.addEventListener('DOMContentLoaded', function () {
    guardInvoiceBookerStandalonePages();
    const user = localStorage.getItem('user');
    if (user) {
        const userNameDisplay = document.getElementById('userNameDisplay');
        const userAvatar = document.querySelector('.user-avatar');
        if (userNameDisplay) userNameDisplay.textContent = user;
        if (userAvatar) userAvatar.textContent = user.substring(0, 2).toUpperCase();
    }
    if (isInvoiceBookerOnlyUser()) {
        applyInvoiceBookerNavRestrictions();
    }
    hideEmbeddedDrawerBackButtons();
});

(function loadGlobalSearchForStandalonePages() {
    if (window.location.pathname.includes('/login')) return;
    if (document.querySelector('.app-shell')) return;
    if (new URLSearchParams(window.location.search).get('embedded') === '1') return;
    // HBL is a print-first document view; keep it distraction-free.
    if (/(^|\/)(hbl-document|generate-hbl)(\.html)?$/i.test(window.location.pathname)) return;

    if (!document.querySelector('link[href*="global-search.css"]')) {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = '/css/global-search.css';
        document.head.appendChild(link);
    }

    if (!document.querySelector('script[src*="global-search.js"]')) {
        const script = document.createElement('script');
        script.src = '/js/global-search.js?v=booker1';
        script.defer = true;
        document.head.appendChild(script);
    }
})();

// ==========================================
// Central Configuration & Constants
// ==========================================


/**
 * Generic helper to populate a select element from a list
 */
function populateDropdown(selectElement, options) {
    if (!selectElement) return;

    // Keep the "Select ..." placeholder if it exists
    const placeholder = selectElement.querySelector('option[value=""]');
    selectElement.innerHTML = '';

    if (placeholder) {
        selectElement.appendChild(placeholder);
    }

    options.forEach(opt => {
        const option = document.createElement('option');
        // Use the full string as the value to ensure consistency with backend/summary displays
        option.value = opt;
        option.textContent = opt;
        selectElement.appendChild(option);
    });
}

/**
 * Navigate to a specific URL
 */
function navigateTo(url) {
    window.location.href = url;
}

/**
 * True when this page is loaded inside the dashboard action drawer iframe.
 */
function isEmbeddedDrawer() {
    return (
        document.documentElement.classList.contains('embedded-mode') ||
        document.body.classList.contains('embedded-mode') ||
        new URLSearchParams(window.location.search).get('embedded') === '1'
    );
}

/**
 * Hide "Back to Dashboard" (and similar) controls — the drawer has its own close/cancel.
 */
function hideEmbeddedDrawerBackButtons() {
    if (!isEmbeddedDrawer()) return;

    document.querySelectorAll(
        '.form-actions .btn-secondary, .step-actions .btn-secondary, .page-header .btn-secondary, .page-header a.btn-secondary'
    ).forEach((btn) => {
        const label = (btn.textContent || '').trim().toLowerCase();
        const oc = (btn.getAttribute('onclick') || '') + (btn.getAttribute('href') || '');
        const isDashboardBack =
            label.includes('back to dashboard') ||
            oc.includes('goBack') ||
            oc.includes('#dashboard') ||
            /location\.href\s*=\s*['"]\/?['"]/.test(oc) ||
            oc.includes("location.href='/") ||
            oc.includes('location.href="/');
        if (isDashboardBack) {
            btn.hidden = true;
            btn.setAttribute('aria-hidden', 'true');
            btn.style.display = 'none';
            btn.tabIndex = -1;
        }
    });
}

/**
 * Common back button logic — no-op inside drawer iframes (avoids loading dashboard in the panel).
 */
function openCreateInvoicePage(enquiryId, options = null) {
    const params = new URLSearchParams({ enquiry_id: String(enquiryId) });
    const o = options && typeof options === 'object' ? options : null;
    if (o) {
        if (o.item_type) params.set('item_type', String(o.item_type));
        if (o.additional_doc_id != null && o.additional_doc_id !== '') {
            params.set('additional_doc_id', String(o.additional_doc_id));
        }
        if (o.currency_mode) params.set('currency_mode', String(o.currency_mode));
    }
    window.location.href = `/create-invoice?${params.toString()}`;
}

window.openCreateInvoicePage = openCreateInvoicePage;

function openProformaInvoicePage(enquiryId) {
    const params = new URLSearchParams({
        enquiry_id: String(enquiryId),
        proforma: '1',
    });
    window.location.href = `/create-invoice?${params.toString()}`;
}
window.openProformaInvoicePage = openProformaInvoicePage;

function goBack() {
    if (isEmbeddedDrawer()) return;

    const path = window.location.pathname || '';
    if (path.includes('finance-details')) {
        window.location.href = '/#finance-payments';
        return;
    }
    if (path.includes('create-invoice')) {
        if (new URLSearchParams(window.location.search).get('proforma') === '1') {
            window.location.href = '/#quotes';
            return;
        }
        window.location.href = '/#finance-invoices';
        return;
    }
    if (path.includes('record-payment')) {
        window.location.href = '/#finance-received';
        return;
    }
    if (path.includes('pricing') || path.includes('upload-track') || path.includes('enquiry')) {
        window.location.href = '/#dashboard';
        return;
    }
    if (window.history.length > 1) {
        window.history.back();
    } else {
        window.location.href = '/';
    }
}

function notifyFinanceParentRefresh(options = {}) {
    if (!isEmbeddedDrawer() || !window.parent) return;
    window.parent.postMessage({
        type: 'finance-saved',
        close: !!options.close,
        section: options.section || null,
        moveToCompleted: !!options.moveToCompleted,
    }, '*');
}

function notifyTrackingParentRefresh(options = {}) {
    if (!isEmbeddedDrawer() || !window.parent) return;
    window.parent.postMessage({
        type: 'tracking-saved',
        moveToCompleted: !!options.moveToCompleted,
    }, '*');
}

window.notifyFinanceParentRefresh = notifyFinanceParentRefresh;
window.notifyTrackingParentRefresh = notifyTrackingParentRefresh;

window.isEmbeddedDrawer = isEmbeddedDrawer;
window.hideEmbeddedDrawerBackButtons = hideEmbeddedDrawerBackButtons;

/**
 * Show a custom modal Notification
 * @param {string} title - The title of the modal
 * @param {string} message - The message content
 * @param {string} type - 'success', 'error', 'info', 'warning'
 * @param {function} onConfirm - Optional callback for the primary button
 */
function showModal(title, message, type = 'info', onConfirm = null) {
    // Check if modal container exists, if not create it
    let overlay = document.querySelector('.modal-overlay');

    if (!overlay) {
        overlay = document.createElement('div');
        overlay.className = 'modal-overlay';
        overlay.innerHTML = `
            <div class="modal-box">
                <div class="modal-header">
                    <div class="modal-title">
                        <div class="modal-icon"></div>
                        <span id="modalTitle"></span>
                    </div>
                    <button class="modal-close" onclick="closeModal()"><i class="fas fa-times"></i></button>
                </div>
                <div class="modal-body" id="modalMessage"></div>
                <div class="modal-footer">
                    <button class="btn btn-secondary" onclick="closeModal()">Close</button>
                </div>
            </div>
        `;
        document.body.appendChild(overlay);
    }

    // Update content
    const iconMap = {
        'success': '<i class="fas fa-check"></i>',
        'error': '<i class="fas fa-exclamation-triangle"></i>',
        'warning': '<i class="fas fa-exclamation-circle"></i>',
        'info': '<i class="fas fa-info"></i>'
    };

    const iconEl = overlay.querySelector('.modal-icon');
    iconEl.className = `modal-icon ${type}`;
    iconEl.innerHTML = iconMap[type] || iconMap['info'];

    const titleEl = document.getElementById('modalTitle');
    if (titleEl) titleEl.textContent = title;

    const msgEl = document.getElementById('modalMessage');
    if (msgEl) msgEl.innerHTML = message; // Use innerHTML to support comparison grids, etc.

    // Handle Confirm Button
    const footer = overlay.querySelector('.modal-footer');
    // Remove any existing confirm button
    const existingConfirm = document.getElementById('modalConfirmBtn');
    if (existingConfirm) existingConfirm.remove();

    if (onConfirm) {
        const confirmBtn = document.createElement('button');
        confirmBtn.className = 'btn btn-primary';
        confirmBtn.id = 'modalConfirmBtn';
        confirmBtn.textContent = 'OK';
        confirmBtn.onclick = () => {
            if (confirmBtn.disabled) return;
            const result = onConfirm();
            // Async confirm: keep dialog open with spinner until the handler finishes
            // (handlers often replace this overlay with a success/error modal).
            if (result && typeof result.then === 'function') {
                const originalLabel = confirmBtn.textContent;
                confirmBtn.disabled = true;
                confirmBtn.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i>';
                const closeBtn = footer.querySelector('.btn-secondary');
                if (closeBtn) closeBtn.disabled = true;
                result.finally(() => {
                    if (document.getElementById('modalConfirmBtn') !== confirmBtn) return;
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = originalLabel;
                    if (closeBtn) closeBtn.disabled = false;
                    closeModal();
                });
                return;
            }
            closeModal();
        };
        footer.appendChild(confirmBtn);
    }

    // Show modal
    document.body.classList.add('app-modal-open');
    setTimeout(() => {
        overlay.classList.add('active');
    }, 10);
}

function closeModal() {
    const overlay = document.querySelector('.modal-overlay');
    if (overlay) {
        overlay.classList.remove('active');
        setTimeout(() => {
            if (!document.querySelector('.modal-overlay.active, .quote-remarks-overlay[style*="flex"]')) {
                document.body.classList.remove('app-modal-open');
            }
        }, 300);
    } else {
        document.body.classList.remove('app-modal-open');
    }
}
