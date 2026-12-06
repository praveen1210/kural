"""Synthetic demo data. No real company data is used anywhere in Kural."""

PURCHASE_ORDERS = [
    {"po_id": "PO-4512", "item": "cement", "unit": "bags", "qty_ordered": 35, "qty_received": 0,
     "block": "B", "supplier": "Sri Murugan Traders"},
    {"po_id": "PO-4513", "item": "steel", "unit": "tonnes", "qty_ordered": 12, "qty_received": 0,
     "block": "B", "supplier": "Chennai Steels"},
    {"po_id": "PO-4520", "item": "cement", "unit": "bags", "qty_ordered": 120, "qty_received": 0,
     "block": "A", "supplier": "Sri Murugan Traders"},
    {"po_id": "PO-4521", "item": "sand", "unit": "cubic metres", "qty_ordered": 40, "qty_received": 0,
     "block": "A", "supplier": "Kaveri Aggregates"},
]

STOCK = {"cement": 18, "steel": 4, "sand": 10, "bricks": 2500}

SOPS = [
    {"id": "SOP-SAF-01", "title": "Reporting an injury on site",
     "text": "Give first aid immediately. Inform the site engineer within 15 minutes. Record the time, block, "
             "floor, worker name and nature of injury. All injury reports must be approved by the site engineer. "
             "Serious injuries: call 108 and stop work in the area."},
    {"id": "SOP-SAF-02", "title": "Working at height",
     "text": "Full-body harness is mandatory above 2 metres. Check guard rails and toe boards before slab work. "
             "No work at height during heavy rain or strong wind."},
    {"id": "SOP-MAT-01", "title": "Receiving cement",
     "text": "Check the delivery challan against the purchase order. Count bags and check the manufacturing "
             "date; cement older than 90 days needs engineer approval. Stack on a raised platform, max 10 bags high, "
             "away from walls. Report any excess or shortage against the PO the same day."},
    {"id": "SOP-QA-01", "title": "Slab casting checklist",
     "text": "Before casting: shuttering and reinforcement inspected and signed off. After casting: start curing "
             "within 24 hours and continue for at least 7 days. Record the casting time and concrete grade."},
]
