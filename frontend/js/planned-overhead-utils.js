/**
 * Planned overheads on the post-SI final quote (INR conversion via Ocean Freight ROE).
 */
(function () {
    function findOceanFreightRoes(containers) {
        let lineRoe = null;
        let clientRoe = null;
        for (const c of containers || []) {
            for (const ch of c.charges || []) {
                if (String(ch.charge_description || '').trim().toLowerCase() !== 'ocean freight') continue;
                const ex = Number(ch.exchange_rate);
                if (Number.isFinite(ex) && ex > 0) lineRoe = ex;
                const curr = String(ch.currency || 'INR').toUpperCase();
                if (curr === 'INR') {
                    clientRoe = 1;
                } else {
                    let vex = Number(ch.vendor_exchange_rate);
                    if (!Number.isFinite(vex) || vex <= 0 || (vex === 1 && lineRoe && lineRoe !== 1)) {
                        vex = lineRoe;
                    }
                    if (Number.isFinite(vex) && vex > 0) clientRoe = vex;
                }
                return { lineRoe, clientRoe };
            }
        }
        return { lineRoe, clientRoe };
    }

    function plannedOverheadInr(row, roes) {
        if (row == null) return 0;
        if (row.amount_inr != null && !Number.isNaN(Number(row.amount_inr))) {
            return Math.round(Number(row.amount_inr));
        }
        const amount = Number(row.amount);
        if (!Number.isFinite(amount) || amount <= 0) return 0;
        const curr = String(row.currency || 'INR').toUpperCase();
        if (curr === 'INR') return Math.round(amount);
        const roe = row.cost_impact === 'deduct_from_client'
            ? (roes?.clientRoe ?? roes?.lineRoe ?? 0)
            : (roes?.lineRoe ?? 0);
        if (!roe || roe <= 0) return 0;
        return Math.round(amount * roe);
    }

    function sumPlannedOverheads(plannedOverheads, containers) {
        const roes = findOceanFreightRoes(containers);
        let lineSide = 0;
        let clientSide = 0;
        (plannedOverheads || []).forEach((row) => {
            const name = String(row.overhead_name || '').trim();
            const amount = Number(row.amount);
            if (!name || !Number.isFinite(amount) || amount <= 0) return;
            const inr = plannedOverheadInr(row, roes);
            if (row.cost_impact === 'deduct_from_client') clientSide += inr;
            else lineSide += inr;
        });
        return { lineSide, clientSide, roes };
    }

    function overheadSideLabel(costImpact) {
        return costImpact === 'deduct_from_client' ? 'Client' : 'Line';
    }

    function renderPlannedOverheadsPreview(plannedOverheads, containers, escapeHtml) {
        const esc = typeof escapeHtml === 'function'
            ? escapeHtml
            : (s) => String(s == null ? '' : s)
                .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;');
        const rows = (plannedOverheads || []).filter((r) => {
            const name = String(r.overhead_name || '').trim();
            const amount = Number(r.amount);
            return name && Number.isFinite(amount) && amount > 0;
        });
        if (!rows.length) {
            return '';
        }
        const roes = findOceanFreightRoes(containers);
        const body = rows.map((r) => {
            const inr = plannedOverheadInr(r, roes);
            const curr = esc((r.currency || 'INR').toUpperCase());
            const amt = Number(r.amount) || 0;
            const amtLabel = curr === 'INR'
                ? `₹${inr.toLocaleString()}`
                : `${curr} ${amt.toLocaleString()} → ₹${inr.toLocaleString()}`;
            return `<tr>
                <td style="padding:6px 0;border-bottom:1px solid var(--border-light,#e2e8f0);font-size:12px;color:var(--navy-800);">${esc(r.overhead_name)}</td>
                <td style="padding:6px 8px;border-bottom:1px solid var(--border-light,#e2e8f0);font-size:11px;color:var(--text-tertiary);">${esc(overheadSideLabel(r.cost_impact))}</td>
                <td style="padding:6px 0;border-bottom:1px solid var(--border-light,#e2e8f0);font-size:12px;text-align:right;font-weight:600;color:var(--navy-800);">${amtLabel}</td>
            </tr>`;
        }).join('');
        return `<table style="width:100%;border-collapse:collapse;margin-top:8px;">
            <thead><tr>
                <th style="text-align:left;font-size:11px;color:var(--text-tertiary);font-weight:600;padding-bottom:4px;">Overhead</th>
                <th style="text-align:left;font-size:11px;color:var(--text-tertiary);font-weight:600;padding-bottom:4px;">Side</th>
                <th style="text-align:right;font-size:11px;color:var(--text-tertiary);font-weight:600;padding-bottom:4px;">INR</th>
            </tr></thead>
            <tbody>${body}</tbody>
        </table>`;
    }

    window.findOceanFreightRoes = findOceanFreightRoes;
    window.plannedOverheadInr = plannedOverheadInr;
    window.sumPlannedOverheads = sumPlannedOverheads;
    window.renderPlannedOverheadsPreview = renderPlannedOverheadsPreview;
})();