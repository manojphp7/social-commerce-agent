"""Payment step of an Instagram order.

1. create_pending_order()  - called when the customer confirms the order.
2. handle_payment()        - graph node: customer sent a payment screenshot
                             (or asked about payment).

The amount check is done by payment_verify.py. This node only decides what to
store and what to answer. All customer texts come from messages.py.
"""

from datetime import datetime

from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB

from agent.state import AgentState
from agent.nodes import cart as cartlib
from agent.nodes.messages import money, t
from database import SessionLocal
from models import SocialOrder, ensure_social_orders_table
from payment_verify import image_fingerprint, verify_payment

# After this many unreadable screenshots the shop team checks it by hand.
MAX_UNCLEAR_ATTEMPTS = 2


def notify_team(order: dict, event: str) -> None:
    """Single place to tell the shop team about an order.

    The order is already saved in `social_orders` (GET /shops/{id}/social-orders).
    Add WhatsApp / Telegram / e-mail here if the team also wants a push message.
    """
    print(
        f"TEAM UPDATE | event={event} | order_id={order['id']} | "
        f"customer={order['sender_id']} | total={order['total']} | "
        f"paid={order['paid']} | status={order['payment_status']}"
    )


def _as_dict(order: SocialOrder) -> dict:
    return {
        "id": order.id,
        "shop_id": order.shop_id,
        "sender_id": order.sender_id,
        "total": float(order.total_amount),
        "paid": float(order.paid_amount or 0),
        "payment_status": order.payment_status,
    }


def create_pending_order(shop_id: int, sender_id: str, items: list[dict]) -> int:
    """Save the confirmed cart. Waiting for the customer's payment."""
    ensure_social_orders_table()

    db = SessionLocal()
    try:
        order = SocialOrder(
            shop_id=shop_id,
            sender_id=str(sender_id),
            items=items,
            total_amount=cartlib.total(items),
            paid_amount=0,
            payments=[],
            payment_status="PENDING",
            order_status="AWAITING_PAYMENT",
        )
        db.add(order)
        db.commit()
        db.refresh(order)
        print("Social order created:", order.id)
        return order.id
    finally:
        db.close()


def _fingerprint_used(db, fingerprint: str) -> bool:
    """Has this payment (UTR or image) already been counted on any order?"""
    probe = cast([{"fingerprint": fingerprint}], JSONB)
    found = db.execute(
        select(SocialOrder.id).where(SocialOrder.payments.contains(probe)).limit(1)
    ).first()
    return found is not None


def handle_payment(state: AgentState) -> dict:
    result = _process_payment(state)

    # Screenshot received: first tell the customer we are verifying, then
    # (right after) the verification result is sent as the normal reply.
    if state.get("intent") == "payment_screenshot":
        result["ack"] = t(state.get("language"), "pay_ack")

    return result


def _process_payment(state: AgentState) -> dict:

    language = state.get("language")
    intent = state.get("intent")
    order_id = state.get("pending_order_id")

    if not order_id:
        return {"reply": t(language, "need_product")}

    ensure_social_orders_table()
    db = SessionLocal()

    try:
        order = db.get(SocialOrder, order_id)

        if order is None:
            return {"reply": t(language, "need_product"), "pending_order_id": None}

        total = float(order.total_amount)
        paid = float(order.paid_amount or 0)
        due = round(total - paid, 2)

        # "payment kaise karu?", "qr bhejo": remind and send the QR again.
        if intent == "payment_help":
            return {
                "reply": t(language, "pay_reminder", due=money(due)),
                "payment_event": "remind",
            }

        # ---- a screenshot arrived ---------------------------------------
        ocr_lines = state.get("ocr_results") or []
        check = verify_payment(ocr_lines, due)
        print("Payment check:", check)

        if check.status == "failed":
            return {"reply": t(language, "pay_failed")}

        if check.status in ("unclear", "not_payment"):
            attempts = (state.get("payment_attempts") or 0) + 1

            if attempts >= MAX_UNCLEAR_ATTEMPTS:
                order.payment_status = "REVIEW"
                db.commit()
                notify_team(_as_dict(order), "needs_manual_review")
                return {
                    "reply": t(language, "pay_review"),
                    "payment_attempts": 0,
                }

            return {
                "reply": t(language, "pay_unclear"),
                "payment_attempts": attempts,
            }

        # ---- a clear amount (ok / short): count it once -----------------
        fingerprint = (
            f"ref:{check.ref}" if check.ref else image_fingerprint(state.get("image_path"))
        )

        if fingerprint and _fingerprint_used(db, fingerprint):
            return {"reply": t(language, "pay_duplicate")}

        payments = list(order.payments or [])
        payments.append(
            {
                "fingerprint": fingerprint,
                "ref": check.ref,
                "amount": check.amount,
                "at": datetime.utcnow().isoformat(timespec="seconds"),
            }
        )
        paid_now = round(paid + check.amount, 2)

        order.payments = payments
        order.paid_amount = paid_now

        if paid_now + 0.009 >= total:
            order.payment_status = "PAID"
            order.order_status = "CONFIRMED"
            order.paid_at = datetime.utcnow()
            db.commit()
            notify_team(_as_dict(order), "paid")
            return {
                "reply": t(language, "pay_success", paid=money(paid_now)),
                "pending_order_id": None,
                "payment_attempts": 0,
            }

        order.payment_status = "PARTIAL"
        db.commit()
        notify_team(_as_dict(order), "partial_payment")
        return {
            "reply": t(
                language,
                "pay_short",
                paid=money(paid_now),
                total=money(total),
                due=money(total - paid_now),
            ),
            "payment_attempts": 0,
        }

    finally:
        db.close()
