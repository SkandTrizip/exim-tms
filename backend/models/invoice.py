from sqlalchemy import Column, Integer, String, Date, DateTime, ForeignKey, Float, Boolean
from sqlalchemy.orm import relationship
from backend.database import Base
import datetime

class Invoice(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, index=True)
    enquiry_id = Column(Integer, ForeignKey("enquiries.id", ondelete="CASCADE"))
    invoice_number = Column(String, index=True, unique=True)
    customer_invoice_no = Column(String, nullable=True)
    invoice_date = Column(Date)
    place_of_supply = Column(String)
    payment_due_date = Column(Date)
    irn = Column(String, nullable=True)
    zoho_invoice_number = Column(String, nullable=True)
    zoho_invoice_date = Column(Date, nullable=True)
    zoho_books_invoice_id = Column(String, nullable=True, index=True)
    zoho_sync_status = Column(String, nullable=True)
    zoho_sync_error = Column(String, nullable=True)
    zoho_synced_at = Column(DateTime, nullable=True)
    zoho_credit_note_id = Column(String, nullable=True)
    zoho_credit_note_number = Column(String, nullable=True)
    # 'all'/'main' -> main invoice, 'additional' -> additional invoice
    item_type = Column(String, default="all")
    # For dual_usd_inr clients: 'usd' | 'inr' on main invoices; null on standard clients
    currency_mode = Column(String, nullable=True)
    # Manual USD→INR ROE entered when the USD invoice draft was created (no live API).
    usd_roe = Column(Float, nullable=True)
    # Payment bank block on PDF: 'inr' | 'usd' — independent of currency_mode / charge lines
    bank_account = Column(String, nullable=True)
    remark = Column(String, nullable=True)
    # Links an additional invoice row to the uploaded ShipmentDocument (document_type='additionalInvoice')
    additional_doc_id = Column(Integer, nullable=True)
    status = Column(String, default="draft")
    
    # Payment Tracking
    is_paid = Column(Boolean, default=False)
    payment_date = Column(Date, nullable=True)
    payment_type = Column(String, nullable=True)
    payment_reference = Column(String, nullable=True)
    received_amount = Column(Float, nullable=True)
    
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    # Relationship to Enquiry
    # enquiry = relationship("Enquiry", back_populates="invoices")
