"""Order status simulator.

The status is a function of time since the order was placed. That makes it correct
even after Render puts the free server to sleep: whoever reads the order next catches
it up. A background task also advances each live order, so open pages get a push.
There is no polling loop, which lets the Neon database sleep when nothing happens.
"""
import asyncio
import time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import config, events
from .db import SessionLocal
from .models import Order, OrderEvent

# (status, seconds after placing)
TIMELINE = [("PLACED", 0), ("ACCEPTED", 20), ("PREPARING", 60), ("OUT_FOR_DELIVERY", 140), ("DELIVERED", 240)]
STATUSES = [status for status, _ in TIMELINE]
FINISHED = ("DELIVERED", "CANCELLED")
CANCELLABLE = ("PLACED", "ACCEPTED")

_tasks: set[asyncio.Task] = set()
_loop: asyncio.AbstractEventLoop | None = None


def catch_up(db: Session, order: Order, now: float | None = None) -> None:
    """Move the order forward through every step whose time has come, one at a time."""
    now = now or time.time()
    while order.status not in FINISHED:
        status, seconds = TIMELINE[STATUSES.index(order.status) + 1]
        due = order.placed_at + seconds / config.SIM_SPEED
        if now < due:
            return
        # Compare-and-set: only one of the task, a reader and a cancel can win a step.
        moved = db.execute(update(Order).where(Order.id == order.id, Order.status == order.status)
                           .values(status=status))
        if moved.rowcount:
            db.add(OrderEvent(order_id=order.id, status=status, at=due))
        db.commit()
        db.refresh(order)
        if moved.rowcount:
            events.publish(order.user_id, "order", {"order_id": order.id, "status": status})


def _catch_up_by_id(order_id: str) -> float | None:
    """Returns the time of the next step, or None when the order is finished."""
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if not order:
            return None
        catch_up(db, order)
        if order.status in FINISHED:
            return None
        return order.placed_at + TIMELINE[STATUSES.index(order.status) + 1][1] / config.SIM_SPEED


async def _follow(order_id: str) -> None:
    while (next_step := await asyncio.to_thread(_catch_up_by_id, order_id)) is not None:
        await asyncio.sleep(max(0.05, next_step - time.time()))


def _spawn(order_id: str) -> None:
    task = asyncio.ensure_future(_follow(order_id))
    _tasks.add(task)  # keep a reference, or Python may garbage-collect the task
    task.add_done_callback(_tasks.discard)


def start(order_id: str) -> None:
    """Called from a worker thread right after an order is placed."""
    if _loop and not _loop.is_closed():
        _loop.call_soon_threadsafe(_spawn, order_id)


def resume_all(loop: asyncio.AbstractEventLoop) -> None:
    """On startup, pick up orders that were live when the server stopped."""
    global _loop
    _loop = loop
    with SessionLocal() as db:
        for order_id in db.scalars(select(Order.id).where(Order.status.not_in(FINISHED))):
            _spawn(order_id)


def stop_all() -> None:
    for task in _tasks:
        task.cancel()
