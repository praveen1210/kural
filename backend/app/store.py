"""Data store for Kural.

Two implementations share one small interface:
  * MemoryStore   – default for local development, tests and the eval harness.
  * FirestoreStore – used on Cloud Run when USE_FIRESTORE=1.

Collections: purchase_orders, stock, receipts, progress, incidents, approvals, audit.
"""
from __future__ import annotations

import copy
import itertools
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Protocol

from . import seed


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store(Protocol):
    def insert(self, collection: str, doc: dict, doc_id: str | None = None) -> str: ...
    def get(self, collection: str, doc_id: str) -> dict | None: ...
    def update(self, collection: str, doc_id: str, fields: dict) -> None: ...
    def query(self, collection: str, **equals: Any) -> list[dict]: ...
    def reset(self) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._data: dict[str, dict[str, dict]] = {}
            self._ids = itertools.count(1)
        for po in seed.PURCHASE_ORDERS:
            self.insert("purchase_orders", copy.deepcopy(po), po["po_id"])
        for item, qty in seed.STOCK.items():
            self.insert("stock", {"item": item, "qty": qty}, item)

    def insert(self, collection: str, doc: dict, doc_id: str | None = None) -> str:
        with self._lock:
            if doc_id is None:
                doc_id = f"{collection[:3].upper()}-{next(self._ids):04d}"
            doc = {**doc, "id": doc_id}
            self._data.setdefault(collection, {})[doc_id] = doc
            return doc_id

    def get(self, collection: str, doc_id: str) -> dict | None:
        with self._lock:
            doc = self._data.get(collection, {}).get(doc_id)
            return copy.deepcopy(doc) if doc else None

    def update(self, collection: str, doc_id: str, fields: dict) -> None:
        with self._lock:
            self._data[collection][doc_id].update(fields)

    def query(self, collection: str, **equals: Any) -> list[dict]:
        with self._lock:
            docs = list(self._data.get(collection, {}).values())
        return [copy.deepcopy(d) for d in docs if all(d.get(k) == v for k, v in equals.items())]

    def dump(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)


class FirestoreStore:
    """Thin Firestore adapter. Requires google-cloud-firestore and ADC credentials."""

    def __init__(self, project: str) -> None:
        from google.cloud import firestore  # imported lazily so local dev needs no GCP libs

        self._db = firestore.Client(project=project or None)
        self._counter = itertools.count(int(datetime.now().timestamp()) % 100000)
        self._seeded = False
        try:
            self._ensure_seeded()
        except Exception:  # database or permissions not ready yet at start-up: try again on first use
            logging.getLogger("kural.store").warning("Firestore not ready at start-up; will seed on first use",
                                                     exc_info=True)

    def _ensure_seeded(self) -> None:
        """A brand-new database has no purchase orders or stock: load the synthetic demo data once."""
        if self._seeded:
            return
        if not list(self._db.collection("purchase_orders").limit(1).stream()):
            self._seed()
            logging.getLogger("kural.store").info("Seeded demo purchase orders and stock")
        self._seeded = True

    def _seed(self) -> None:
        for po in seed.PURCHASE_ORDERS:
            self.insert("purchase_orders", copy.deepcopy(po), po["po_id"])
        for item, qty in seed.STOCK.items():
            self.insert("stock", {"item": item, "qty": qty}, item)

    def reset(self) -> None:
        for name in ("purchase_orders", "stock", "receipts", "progress", "incidents", "resource_requests",
                     "approvals", "audit", "usage", "messages", "photos", "turns", "latency"):
            for snap in self._db.collection(name).stream():
                snap.reference.delete()
        self._seed()

    def insert(self, collection: str, doc: dict, doc_id: str | None = None) -> str:
        if doc_id is None:
            doc_id = f"{collection[:3].upper()}-{next(self._counter):05d}"
        self._db.collection(collection).document(doc_id).set({**doc, "id": doc_id})
        return doc_id

    def get(self, collection: str, doc_id: str) -> dict | None:
        if collection in ("purchase_orders", "stock"):
            self._ensure_seeded()
        snap = self._db.collection(collection).document(doc_id).get()
        return snap.to_dict() if snap.exists else None

    def update(self, collection: str, doc_id: str, fields: dict) -> None:
        self._db.collection(collection).document(doc_id).update(fields)

    def query(self, collection: str, **equals: Any) -> list[dict]:
        if collection in ("purchase_orders", "stock"):
            self._ensure_seeded()
        q = self._db.collection(collection)
        for k, v in equals.items():
            q = q.where(k, "==", v)
        return [s.to_dict() for s in q.stream()]

    def dump(self) -> dict:
        out = {}
        for name in ("purchase_orders", "stock", "receipts", "progress", "incidents", "resource_requests",
                     "approvals", "audit", "usage", "messages", "photos", "turns", "latency"):
            out[name] = {s.id: s.to_dict() for s in self._db.collection(name).stream()}
        return out


def make_store() -> Store:
    from .config import settings

    if settings.use_firestore:
        return FirestoreStore(settings.project)
    return MemoryStore()
