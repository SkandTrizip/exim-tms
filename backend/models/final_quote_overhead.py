from sqlalchemy import Column, Integer, String, Float, ForeignKey, DateTime, Text
from sqlalchemy.orm import relationship
from backend.database import Base
import datetime


class FinalQuoteOverhead(Base):
    """
    Optional overhead lines declared when saving the post-SI final quote.
    Synced to overhead_payments (to_be_booked) for Finance — not invoice charge lines.
    """
    __tablename__ = "final_quote_overheads"

    id = Column(Integer, primary_key=True, index=True)
    final_quote_id = Column(
        Integer,
        ForeignKey("final_quotes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    enquiry_id = Column(
        Integer,
        ForeignKey("enquiries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    overhead_id = Column(Integer, ForeignKey("overheads.id", ondelete="SET NULL"), nullable=True)
    overhead_name = Column(String, nullable=False)

    # add_to_shipping_line (line side) | deduct_from_client (client side)
    cost_impact = Column(String, default="add_to_shipping_line", nullable=False)

    amount = Column(Float, nullable=False)
    currency = Column(String, default="INR")
    description = Column(Text, nullable=True)
    sort_order = Column(Integer, default=0)

    pay_to_type = Column(String, default="payee")
    payee_id = Column(Integer, ForeignKey("payees.id", ondelete="SET NULL"), nullable=True)
    payee_name = Column(String, nullable=True)

    overhead_payment_id = Column(
        Integer,
        ForeignKey("overhead_payments.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )

    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    final_quote = relationship("FinalQuote", back_populates="planned_overheads")