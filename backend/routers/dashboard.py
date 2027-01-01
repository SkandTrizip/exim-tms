from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session
from sqlalchemy import func, distinct
from typing import List, Optional
from backend.database import get_db
from backend.models.enquiry import Enquiry
from backend.models.quote import Quote
from backend.models.document import ShipmentDocument
from backend.models.user import User
from backend.routers.auth import require_user
from backend.services.analytics_service import get_dashboard_analytics
from backend.services.client_monthly_export import build_client_monthly_workbook, months_to_show
from backend.services.globe_service import get_shipment_globe_data
from backend.utils.logger import logger

router = APIRouter()

def _count_or_zero(db, label: str, query_fn):
    """Run a count query; log and return 0 if the DB schema is out of sync."""
    try:
        return query_fn()
    except Exception as e:
        logger.error(f"Dashboard stat '{label}' failed: {e}")
        db.rollback()
        return 0


@router.get("/stats")
def get_dashboard_stats(db: Session = Depends(get_db)):
    """
    Get dashboard statistics:
    1. Total Enquiry
    2. Pending at Pricing (No 'sent' or 'accepted' quotes)
    3. Pending for Client Confirmation (Has 'sent' quote but no 'accepted' quote)
    4. Booking Secured (Documents uploaded)
    """
    from backend.models.shipment_status import ShipmentStatus

    # 1. Total Enquiry (exclude voided sales from overview counts)
    total_enquiries = _count_or_zero(
        db,
        "total_enquiries",
        lambda: db.query(Enquiry).filter(Enquiry.is_void == False).count(),
    )

    active_enquiry = Enquiry.is_void == False

    # 2. Pending at Pricing — no quotes yet
    pending_at_pricing = _count_or_zero(
        db,
        "pending_at_pricing",
        lambda: db.query(Enquiry).outerjoin(Quote).filter(active_enquiry, Quote.id == None).count(),
    )

    enquiries_with_quotes = db.query(Quote.enquiry_id).distinct()
    enquiries_accepted = db.query(Quote.enquiry_id).filter(Quote.status == 'accepted').distinct()

    # 3. Pending for Client Confirmation
    pending_confirmation = _count_or_zero(
        db,
        "pending_confirmation",
        lambda: db.query(Enquiry)
        .filter(active_enquiry)
        .filter(Enquiry.id.in_(enquiries_with_quotes))
        .filter(Enquiry.id.notin_(enquiries_accepted))
        .count(),
    )

    def _ops_pending(milestone_col):
        return lambda: db.query(Enquiry).outerjoin(ShipmentStatus).filter(
            active_enquiry,
            Enquiry.stage >= 3,
            milestone_col == None,
        ).count()

    booking_pending = _count_or_zero(db, "booking_pending", _ops_pending(ShipmentStatus.booking_confirmed))
    si_pending = _count_or_zero(db, "si_pending", _ops_pending(ShipmentStatus.si_submitted))
    bl_pending = _count_or_zero(db, "bl_pending", _ops_pending(ShipmentStatus.bl_received))
    sob_pending = _count_or_zero(db, "sob_pending", _ops_pending(ShipmentStatus.sob))

    try:
        from backend.models.invoice import Invoice
        invoices_raised = db.query(Invoice).count()
    except Exception as e:
        logger.error(f"Error querying invoices_raised: {e}")
        invoices_raised = 0
    
    payment_pending = _count_or_zero(
        db,
        "payment_pending",
        lambda: db.query(Enquiry).outerjoin(ShipmentStatus).filter(
            active_enquiry,
            Enquiry.stage >= 3,
            ShipmentStatus.inv_raised != None,
            ShipmentStatus.pay_client == None,
        ).count(),
    )

    from backend.models.finance import ShippingPayment
    payments_made = db.query(ShippingPayment).count()

    try:
        received_payments = db.query(Invoice).filter(Invoice.is_paid == True).count()
    except Exception as e:
        logger.error(f"Error querying received_payments: {e}")
        received_payments = 0

    return {
        "total_enquiries": total_enquiries,
        "pending_at_pricing": pending_at_pricing,
        "pending_client_confirmation": pending_confirmation,
        "booking_pending": booking_pending,
        "si_pending": si_pending,
        "bl_pending": bl_pending,
        "sob_pending": sob_pending,
        "invoices_raised": invoices_raised,
        "payment_pending": payment_pending,
        "payments_made": payments_made,
        "received_payments": received_payments
    }


@router.get("/analytics")
def get_dashboard_analytics_endpoint(
    month: Optional[str] = None,
    month_from: Optional[str] = None,
    month_to: Optional[str] = None,
    metric: str = "both",
    fy: Optional[str] = None,
    client_name: Optional[str] = None,
    client_names: Optional[List[str]] = Query(None),
    container_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """
    Cost, revenue, margin and per-enquiry economics by Indian FY (Apr–Mar).
    Optional filters: fy, month / month_from+month_to, metric=cost|revenue|net_margin|gross_margin.
    """
    try:
        return get_dashboard_analytics(
            db,
            month=month or None,
            month_from=month_from or None,
            month_to=month_to or None,
            metric=metric,
            fy=fy or None,
            client_name=client_name or None,
            client_names=client_names,
            container_type=container_type or None,
        )
    except Exception as e:
        logger.error(f"Dashboard analytics failed: {e}")
        db.rollback()
        return {
            "summary": {
                "valid_enquiries": 0,
                "total_cost_inr": 0,
                "total_revenue_inr": 0,
                "capture_inr": 0,
                "gross_margin_inr": 0,
                "gross_margin_pct": None,
                "gross_cost_inr": 0,
                "gross_revenue_inr": 0,
                "margin_pct": None,
            },
            "monthly_series": [],
            "available_months": [],
            "available_financial_years": [],
            "enquiries": [],
            "ongoing_enquiries": [],
        }


@router.get("/client-monthly.xlsx")
def download_client_monthly_excel(
    month_from: Optional[str] = None,
    month_to: Optional[str] = None,
    fy: Optional[str] = None,
    client_names: Optional[List[str]] = Query(None),
    container_type: Optional[str] = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_user),
):
    """Client-wise monthly revenue, cost and margin, with the same filters as /analytics."""
    data = get_dashboard_analytics(
        db,
        month_from=month_from or None,
        month_to=month_to or None,
        fy=fy or None,
        client_names=client_names,
        container_type=container_type or None,
    )
    rows = data["enquiries"]
    months = months_to_show([m["month"] for m in data["monthly_series"]])
    if not any(r["si_month"] in months for r in rows):
        raise HTTPException(status_code=404, detail="No settled jobs for the selected filters.")

    labels = [m["label"] for m in data["monthly_series"] if m["month"] in months]
    period = labels[0] if len(labels) == 1 else f"{labels[0]} – {labels[-1]}"
    summary = data["summary"]
    filters = []
    if summary["filter_client_names"]:
        filters.append("Clients: " + ", ".join(summary["filter_client_names"]))
    if summary["filter_container_type"]:
        filters.append("Container: " + summary["filter_container_type"])

    filename = f"client-monthly_{months[0]}_to_{months[-1]}.xlsx"
    return Response(
        content=build_client_monthly_workbook(rows, months, period=period, filters=" · ".join(filters)),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/shipment-globe")
def get_shipment_globe_endpoint(db: Session = Depends(get_db)):
    """
    Origin/destination ports and routes with lat/lng for the dashboard globe.
    Coordinates resolved from port_code master (UN/LOCODE DMS).
    """
    try:
        return get_shipment_globe_data(db)
    except Exception as e:
        logger.error(f"Shipment globe failed: {e}")
        db.rollback()
        return {
            "summary": {
                "trips": 0,
                "resolved_trips": 0,
                "unresolved_trips": 0,
                "origin_ports": 0,
                "destination_ports": 0,
                "routes": 0,
            },
            "origins": [],
            "destinations": [],
            "routes": [],
        }
