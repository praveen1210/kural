"""Runs the Firestore adapter against a small in-memory fake of the Firestore client API."""
import sys
import types as pytypes

from app import store as store_mod
from app.tools import Tools


class _Snap:
    def __init__(self, ref, data):
        self.reference, self.id, self._data = ref, ref.id, data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _Doc:
    def __init__(self, coll, doc_id):
        self.coll, self.id = coll, doc_id

    def set(self, data):
        self.coll.data[self.id] = dict(data)

    def get(self):
        return _Snap(self, self.coll.data.get(self.id))

    def update(self, fields):
        self.coll.data[self.id].update(fields)

    def delete(self):
        self.coll.data.pop(self.id, None)


class _Query:
    def __init__(self, coll, filters=(), limit=None):
        self.coll, self.filters, self._limit = coll, list(filters), limit

    def where(self, field, op, value):
        assert op == "=="
        return _Query(self.coll, self.filters + [(field, value)], self._limit)

    def limit(self, n):
        return _Query(self.coll, self.filters, n)

    def stream(self):
        out = [_Snap(_Doc(self.coll, k), v) for k, v in list(self.coll.data.items())
               if all(v.get(f) == val for f, val in self.filters)]
        return out[: self._limit] if self._limit else out


class _Coll(_Query):
    def __init__(self):
        self.data = {}
        super().__init__(self)

    def document(self, doc_id):
        return _Doc(self, doc_id)


class _Client:
    def __init__(self, project=None):
        self.colls = {}

    def collection(self, name):
        return self.colls.setdefault(name, _Coll())


def test_firestore_store_seeds_and_runs_the_full_flow(monkeypatch):
    fake = pytypes.ModuleType("google.cloud.firestore")
    fake.Client = _Client
    cloud = sys.modules.get("google.cloud") or pytypes.ModuleType("google.cloud")
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setattr(cloud, "firestore", fake, raising=False)
    monkeypatch.setitem(sys.modules, "google.cloud.firestore", fake)

    st = store_mod.FirestoreStore("kural-hackathon")
    assert st.get("purchase_orders", "PO-4512")["qty_ordered"] == 35   # seeded on first start
    t = Tools(st, actor="supervisor:test")
    m = t.log_material("cement", 40, "B", supplier="Ramco")
    assert m["flags"][0]["type"] == "po_excess"
    i = t.raise_incident("worker injury", "B", "minor")
    assert t.raise_incident("worker injury again", "B", "major")["duplicate"]
    assert t.decide_approval(i["approval_id"], "approved", "Er. Lakshmi")["ok"]
    assert t.check_status("safety")["items"][0]["status"] == "approved"
    st2 = store_mod.FirestoreStore("kural-hackathon")  # a second start must not re-seed over real data
    assert st2.get("purchase_orders", "PO-4512") is not None
    st.reset()
    assert st.query("incidents") == [] and st.get("purchase_orders", "PO-4512")["qty_received"] == 0


def test_firestore_seeds_on_first_use_if_start_up_failed(monkeypatch):
    fake = pytypes.ModuleType("google.cloud.firestore")

    class Flaky(_Client):
        calls = 0

        def collection(self, name):
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise RuntimeError("database not ready")   # first call at start-up fails
            return super().collection(name)

    fake.Client = Flaky
    cloud = sys.modules.get("google.cloud") or pytypes.ModuleType("google.cloud")
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setattr(cloud, "firestore", fake, raising=False)
    monkeypatch.setitem(sys.modules, "google.cloud.firestore", fake)

    st = store_mod.FirestoreStore("kural-hackathon")          # start-up seeding fails, app still starts
    assert Tools(st).check_stock("cement")["qty"] == 18         # first use seeds the demo data
    assert st.get("purchase_orders", "PO-4512")["qty_ordered"] == 35
