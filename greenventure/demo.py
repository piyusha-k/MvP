"""Demo mode: a sample business built through the real engine, so the dashboard can be shown without an API key.

Everything goes through the same `update_business_model` and `rate_sustainability` code paths the agent uses
(including citation checks), so the demo is an honest picture of what the agent produces. Numbers the fact
sheet does not have are labelled as assumptions.
"""

from __future__ import annotations

from .session import Session

BASELINE = {
    "variant": "baseline",
    "reason": "Demo: mobile car wash pitch",
    "profile": {
        "idea": "Mobile car wash that comes to offices and villas (demo)",
        "location": "Dubai",
        "customers": "Office workers and villa owners who want their car washed while parked",
        "value_proposition": "A hand wash where the car already is - no trip, no queue",
        "revenue_model": "AED per wash, paid by app; monthly plans later",
        "currency": "AED",
        "environmental_verdict": (
            "As pitched, a hose wash uses about 150 litres of desalinated water per car and the petrol vans emit "
            "most of the carbon. Detergent runoff into storm drains is a real harm. Rinseless washing and electric "
            "vans fix the worst of it."
        ),
    },
    "inputs": [
        {"name": "vans", "label": "Vans", "unit": "vans", "likely": 3, "source": "user"},
        {"name": "washes_per_van_day", "label": "Washes per van per day", "unit": "washes/day",
         "likely": 12, "pessimistic": 8, "optimistic": 16, "source": "assumption",
         "note": "About 40 minutes per wash over a 9-hour day, minus travel"},
        {"name": "days", "label": "Working days per year", "unit": "days", "likely": 330, "source": "user"},
        {"name": "price", "label": "Price per wash", "unit": "AED", "likely": 60, "pessimistic": 50,
         "optimistic": 70, "source": "user"},
        {"name": "water_l", "label": "Water per wash", "unit": "L", "likely": 150, "pessimistic": 200,
         "optimistic": 120, "source": "assumption", "note": "Typical pressure-hose hand wash"},
        {"name": "water_price", "label": "Commercial water price", "unit": "AED/m3", "likely": 10.12,
         "source": "fact:WA-01", "note": "4.6 fils per imperial gallon x 219.969 gallons per m3"},
        {"name": "desal_kwh", "label": "Desalination energy", "unit": "kWh/m3", "likely": 3.5,
         "pessimistic": 4.5, "optimistic": 3.2, "source": "fact:WA-02"},
        {"name": "grid_ef", "label": "Grid emission factor", "unit": "kg CO2e/kWh", "likely": 0.4041,
         "source": "fact:EN-03"},
        {"name": "fuel_l_day", "label": "Petrol per van per day", "unit": "L/day", "likely": 15,
         "pessimistic": 20, "optimistic": 12, "source": "assumption", "note": "About 120 km of city driving"},
        {"name": "petrol_price", "label": "Petrol price", "unit": "AED/L", "likely": 3.0, "pessimistic": 3.3,
         "optimistic": 2.7, "source": "assumption", "note": "Recent Dubai pump prices; changes monthly"},
        {"name": "petrol_co2", "label": "CO2 per litre of petrol", "unit": "kg/L", "likely": 2.348,
         "source": "fact:CA-01", "note": "8,887 g per US gallon / 3.785 L"},
        {"name": "chem_aed", "label": "Detergent and wax per wash", "unit": "AED", "likely": 3,
         "pessimistic": 4, "optimistic": 2.5, "source": "assumption", "note": "Supplier quotes to confirm"},
        {"name": "chem_l", "label": "Detergent per wash", "unit": "L", "likely": 0.1, "source": "assumption",
         "note": "Diluted shampoo concentrate"},
        {"name": "chem_runoff", "label": "Share of detergent rinsed to drains", "unit": "share", "likely": 1,
         "source": "assumption", "note": "Hose rinse sends all of it to the storm drain"},
        {"name": "petrol_kwh_l", "label": "Energy in petrol", "unit": "kWh/L", "likely": 8.9, "source": "assumption",
         "note": "About 32 MJ per litre"},
        {"name": "ev_kwh_day", "label": "Charging per van per day", "unit": "kWh/day", "likely": 0, "source": "calc",
         "note": "Petrol vans do not charge"},
        {"name": "power_price", "label": "Electricity price", "unit": "AED/kWh", "likely": 0.44,
         "source": "fact:EN-01,EN-02", "note": "38 fils top slab + 6 fils fuel surcharge"},
        {"name": "staff_per_van", "label": "Washers per van", "unit": "people", "likely": 2, "source": "user"},
        {"name": "wage_month", "label": "Cost per washer", "unit": "AED/month", "likely": 4000,
         "pessimistic": 4500, "optimistic": 3500, "source": "assumption", "note": "Salary, visa and housing"},
        {"name": "van_running", "label": "Insurance, permits, maintenance per van", "unit": "AED/yr",
         "likely": 18000, "pessimistic": 24000, "optimistic": 15000, "source": "assumption", "note": "To confirm with insurer"},
        {"name": "marketing", "label": "Marketing", "unit": "AED/yr", "likely": 24000, "source": "user"},
        {"name": "commission", "label": "Payment and app fees", "unit": "share of sales", "likely": 0.10,
         "pessimistic": 0.12, "optimistic": 0.08, "source": "assumption", "note": "Card fees plus app store share"},
        {"name": "van_cost", "label": "Fitted van", "unit": "AED", "likely": 120000, "pessimistic": 140000,
         "optimistic": 100000, "source": "assumption", "note": "Used van plus tank, pump and fit-out"},
        {"name": "app_cost", "label": "Booking app and launch", "unit": "AED", "likely": 40000,
         "source": "user"},
    ],
    "lines": [
        {"id": "washes_year", "kind": "metric", "label": "Washes per year", "formula": "vans * washes_per_van_day * days", "unit": "washes"},
        {"id": "water_m3", "kind": "metric", "label": "Water used", "formula": "washes_year * water_l / 1000", "unit": "m3"},
        {"id": "fleet", "kind": "capex", "label": "Vans", "formula": "vans * van_cost"},
        {"id": "launch", "kind": "capex", "label": "App and launch", "formula": "app_cost"},
        {"id": "sales", "kind": "revenue", "label": "Wash sales", "formula": "washes_year * price"},
        {"id": "staff", "kind": "opex", "label": "Washers", "formula": "vans * staff_per_van * wage_month * 12"},
        {"id": "fuel", "kind": "opex", "label": "Petrol", "formula": "vans * fuel_l_day * days * petrol_price"},
        {"id": "charging", "kind": "opex", "label": "Charging", "formula": "vans * ev_kwh_day * days * power_price"},
        {"id": "running", "kind": "opex", "label": "Van running costs", "formula": "vans * van_running"},
        {"id": "promo", "kind": "opex", "label": "Marketing", "formula": "marketing"},
        {"id": "fees", "kind": "opex", "label": "Payment and app fees", "formula": "sales * commission"},
        {"id": "water_bill", "kind": "opex", "label": "Water", "formula": "water_m3 * water_price"},
        {"id": "chemicals", "kind": "opex", "label": "Detergent", "formula": "washes_year * chem_aed"},
        {"id": "water_use", "kind": "impact", "category": "water", "label": "Desalinated water", "formula": "water_m3", "unit": "m3/yr"},
        {"id": "energy_use", "kind": "impact", "category": "energy", "label": "Energy (vans + water)",
         "formula": "vans * days * (fuel_l_day * petrol_kwh_l + ev_kwh_day) + water_m3 * desal_kwh", "unit": "kWh/yr"},
        {"id": "co2", "kind": "impact", "category": "carbon", "label": "Carbon (vans + water)",
         "formula": "(vans * days * (fuel_l_day * petrol_co2 + ev_kwh_day * grid_ef) + water_m3 * desal_kwh * grid_ef) / 1000",
         "unit": "t CO2e/yr"},
        {"id": "runoff", "kind": "impact", "category": "waste", "label": "Detergent to storm drains",
         "formula": "washes_year * chem_l * chem_runoff", "unit": "L/yr"},
    ],
}

GREENER = {
    "variant": "greener",
    "copy_from": "baseline",
    "variant_description": "Rinseless wash (no runoff), biodegradable products, electric vans charged on the DEWA grid",
    "reason": "Demo: greener alternative",
    "inputs": [
        {"name": "water_l", "label": "Water per wash", "unit": "L", "likely": 8, "pessimistic": 12, "optimistic": 6,
         "source": "assumption", "note": "Rinseless products: one bucket per car, no runoff"},
        {"name": "chem_aed", "label": "Rinseless product per wash", "unit": "AED", "likely": 4.5,
         "pessimistic": 5.5, "optimistic": 4, "source": "assumption", "note": "Premium biodegradable concentrate"},
        {"name": "van_cost", "label": "Fitted electric van", "unit": "AED", "likely": 170000, "pessimistic": 190000,
         "optimistic": 150000, "source": "assumption", "note": "Electric van plus fit-out"},
        {"name": "fuel_l_day", "label": "Petrol per van per day", "unit": "L/day", "likely": 0, "source": "calc",
         "note": "Electric vans burn no petrol"},
        {"name": "ev_kwh_day", "label": "Charging per van per day", "unit": "kWh/day", "likely": 30,
         "pessimistic": 36, "optimistic": 25, "source": "assumption", "note": "About 0.25 kWh/km over 120 km"},
        {"name": "chem_runoff", "label": "Share of product rinsed to drains", "unit": "share", "likely": 0,
         "source": "assumption", "note": "Rinseless: wiped off with microfibre, nothing rinsed away"},
    ],
}

RATINGS = {
    "baseline": [
        ("water", 18, "About 150 litres of desalinated water per car, roughly 1,800 m3 a year for three vans - far "
         "above rinseless methods.", ["water_use", "fact:WA-02"], "Switch to rinseless washing (about 8 litres per car)."),
        ("carbon", 32, "Petrol vans burn about 15 litres a day each; fuel is most of the carbon line.",
         ["co2", "fact:CA-01"], "Electric vans charged on the grid."),
        ("energy", 40, "Petrol vans burn well over 100,000 kWh of fuel energy a year, plus the energy to desalinate the wash water.",
         ["energy_use", "fact:WA-02"], "Electric vans: an electric motor uses about a third of the energy."),
        ("waste", 30, "About 100 ml of detergent per car flows to storm drains, which run to the sea untreated.",
         ["runoff"], "Rinseless, biodegradable products leave no runoff."),
        ("biodiversity", 35, "Detergent and road grime in storm-drain runoff reach the Gulf's coastal waters.",
         ["runoff"], "Eliminate runoff."),
        ("materials", 55, "Standard plastic-packed detergents and microfibre; typical for the sector.",
         ["assumption"], "Refill concentrates in returnable drums."),
        ("end_of_life", 50, "Used vans are resold; tanks and pumps can be refitted. Typical.",
         ["fleet"], "Lease vans so the manufacturer takes them back."),
    ],
    "greener": [
        ("water", 88, "Rinseless washing uses about 8 litres per car, a cut of about 95 per cent.",
         ["water_use"], "Collect and reuse greywater at fixed sites."),
        ("carbon", 72, "No petrol; charging on today's grid still emits, but far less than fuel.",
         ["co2", "fact:EN-03"], "Charge from rooftop solar where offices offer it."),
        ("energy", 68, "Electric vans and the water cut bring total energy down by roughly four fifths.",
         ["energy_use"], "Solar charging."),
        ("waste", 82, "Rinseless products are wiped off with microfibre; nothing reaches the drains.",
         ["runoff"], "Launder microfibre with a filter that catches fibres."),
        ("biodiversity", 78, "No runoff to storm drains or the sea.", ["runoff"], ""),
        ("materials", 60, "Biodegradable concentrate; packaging still single-use.", ["assumption"],
         "Returnable drums."),
        ("end_of_life", 55, "Electric van batteries can go to second-life storage; the take-back route needs confirming.",
         ["fleet"], "Lease with manufacturer battery take-back."),
    ],
}


def _rating_args(variant: str) -> dict:
    return {
        "variant": variant,
        "reason": "Demo: sustainability scorecard",
        "ratings": [
            {"dimension": d, "score": s, "rationale": r, "evidence": e, "improvement": i}
            for d, s, r, e, i in RATINGS[variant]
        ],
    }


PLAN = [
    {"title": "Clarify the idea, budget and customers", "status": "done"},
    {"title": "Gather water, energy and fuel facts", "status": "done"},
    {"title": "Model the money", "status": "done"},
    {"title": "Check the impact on nature and rate it", "status": "done"},
    {"title": "Design a greener version", "status": "done"},
    {"title": "Recommend and refine with the entrepreneur", "status": "in_progress"},
]


def load_demo(session: Session) -> None:
    """Build the sample business into an (empty) session. Raises if the engine rejects anything."""
    for args in (BASELINE, GREENER):
        out = session.model.update(args, session.validate_source)
        if out.get("rejected"):
            raise RuntimeError(f"demo data rejected: {out['rejected']}")
    for variant in ("baseline", "greener"):
        out = session.model.rate_sustainability(_rating_args(variant), session.validate_source)
        if out.get("rejected"):
            raise RuntimeError(f"demo ratings rejected: {out['rejected']}")
    session.plan = [dict(s) for s in PLAN]
    # the Sources line for the demo reply: what the demo model and scorecard actually cite
    entries = [{"name": "update_business_model", "ok": True, "input": a, "result": {}} for a in (BASELINE, GREENER)]
    entries += [{"name": "rate_sustainability", "ok": True, "input": _rating_args(v), "result": {}}
                for v in ("baseline", "greener")]
    sources = {**session.reply_sources(entries), "tools_used": 0}  # demo data, no tools were run
    session.transcript.append({
        "role": "assistant",
        "text": "Demo loaded: a mobile car wash in Dubai. The scorecard shows water, waste and carbon as the "
                "hotspots, and the greener version fixes most of them. Try the what-if sliders, or add an API key "
                "to talk to me about your own idea.",
        "sources": sources,
    })
