"""
============================================================
Generate the bundled demo datasets (deterministic)
============================================================
Run from backend/:
    python scripts/generate_sample_data.py

Creates realistic synthetic data in backend/sample_data/ that
exercises every feature of the platform:
  • retail_sales.csv     — trend + seasonality (forecasting),
                           injected bulk orders (anomalies)
  • employee_analytics.csv — distinct employee profiles (clustering)
  • city_air_quality.csv — daily AQI for Indian cities with
                           pollution spikes (geo filters, anomalies)
============================================================
"""

from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent.parent / "sample_data"
SEED = 20240101


def retail_sales(rng: np.random.Generator) -> pd.DataFrame:
    catalog = {
        "Electronics": {"Laptop": 899, "Smartphone": 649, "Headphones": 129, "Smartwatch": 249, "Tablet": 449},
        "Furniture":   {"Office Chair": 189, "Standing Desk": 429, "Bookshelf": 119, "Sofa": 799},
        "Office Supplies": {"Printer Paper": 24, "Notebook Pack": 12, "Ink Cartridge": 39, "Desk Organizer": 29},
        "Apparel":     {"Running Shoes": 99, "Jacket": 139, "T-Shirt": 25, "Backpack": 59},
    }
    regions = {"North": 1.15, "South": 0.95, "East": 1.0, "West": 1.1, "Central": 0.8}
    segments = ["Consumer", "Corporate", "Small Business"]
    channels = ["Online", "In-Store", "Wholesale"]

    rows = []
    dates = pd.date_range("2023-01-01", "2024-12-31", freq="D")
    order_id = 100000
    for day in dates:
        t = (day - dates[0]).days / len(dates)
        seasonal = 1 + 0.25 * np.sin(2 * np.pi * (day.dayofyear - 80) / 365)   # summer peak
        holiday = 1.6 if day.month == 11 and day.day >= 20 or day.month == 12 and day.day <= 24 else 1.0
        weekend = 1.2 if day.dayofweek >= 5 else 1.0
        n_orders = rng.poisson(3 * (1 + 0.6 * t) * seasonal * holiday * weekend)
        for _ in range(n_orders):
            category = rng.choice(list(catalog), p=[0.38, 0.17, 0.25, 0.20])
            product = rng.choice(list(catalog[category]))
            weights = np.array(list(regions.values()))
            region = rng.choice(list(regions), p=weights / weights.sum())
            base_price = catalog[category][product]
            unit_price = round(base_price * rng.uniform(0.92, 1.08), 2)
            units = int(rng.integers(1, 6 if base_price > 100 else 15))
            discount = float(rng.choice([0, 0, 0, 0.05, 0.1, 0.15, 0.2]))
            revenue = round(unit_price * units * (1 - discount), 2)
            margin = {"Electronics": 0.18, "Furniture": 0.24, "Office Supplies": 0.35, "Apparel": 0.42}[category]
            profit = round(revenue * (margin - discount * 0.9) + rng.normal(0, revenue * 0.03), 2)
            rows.append({
                "order_id": order_id,
                "order_date": day.date().isoformat(),
                "region": region,
                "channel": rng.choice(channels, p=[0.55, 0.35, 0.10]),
                "customer_segment": rng.choice(segments, p=[0.55, 0.30, 0.15]),
                "category": category,
                "product": product,
                "units": units,
                "unit_price": unit_price,
                "discount": discount,
                "revenue": revenue,
                "profit": profit,
                "customer_rating": round(float(np.clip(rng.normal(4.2, 0.6), 1, 5)), 1),
            })
            order_id += 1

    df = pd.DataFrame(rows)
    # Inject a handful of unusual bulk orders for the anomaly detector
    spikes = rng.choice(df.index, size=12, replace=False)
    df.loc[spikes, "units"] = rng.integers(80, 150, size=12)
    df.loc[spikes, "revenue"] = (df.loc[spikes, "units"] * df.loc[spikes, "unit_price"]).round(2)
    df.loc[spikes, "profit"] = (df.loc[spikes, "revenue"] * 0.12).round(2)
    return df


def employee_analytics(rng: np.random.Generator) -> pd.DataFrame:
    departments = {
        "Engineering": (1_400_000, 0.30), "Data Science": (1_600_000, 0.12), "Sales": (900_000, 0.20),
        "Marketing": (950_000, 0.12), "Finance": (1_100_000, 0.10), "HR": (800_000, 0.08), "Operations": (750_000, 0.08),
    }
    cities = ["Bangalore", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai", "Kolkata", "Ahmedabad"]
    levels = ["Junior", "Mid", "Senior", "Lead", "Manager"]

    rows = []
    for i in range(1, 801):
        dept = rng.choice(list(departments), p=[v[1] for v in departments.values()])
        level_idx = int(rng.choice(range(5), p=[0.30, 0.30, 0.22, 0.10, 0.08]))
        experience = round(float(np.clip(level_idx * 3 + rng.normal(2, 1.5), 0, 30)), 1)
        age = int(np.clip(22 + experience + rng.normal(2, 2), 21, 60))
        salary = departments[dept][0] * (1 + 0.45 * level_idx) * rng.uniform(0.85, 1.2)
        performance = round(float(np.clip(rng.normal(3.4 + 0.1 * level_idx, 0.7), 1, 5)), 1)
        satisfaction = round(float(np.clip(rng.normal(3.5, 0.9) + (performance - 3.4) * 0.3, 1, 5)), 1)
        remote = bool(rng.random() < (0.55 if dept in ("Engineering", "Data Science") else 0.25))
        overtime = int(np.clip(rng.normal(6 + (5 if dept == "Sales" else 0), 4), 0, 30))
        attrition_risk = (5 - satisfaction) * 0.12 + overtime * 0.01 - level_idx * 0.03
        rows.append({
            "employee_id": f"EMP{i:04d}",
            "department": dept,
            "job_level": levels[level_idx],
            "city": rng.choice(cities),
            "age": age,
            "years_experience": experience,
            "annual_salary_inr": int(round(salary, -3)),
            "performance_score": performance,
            "satisfaction_score": satisfaction,
            "training_hours": int(np.clip(rng.normal(30, 12), 0, 90)),
            "overtime_hours_per_week": overtime,
            "remote": remote,
            "left_company": bool(rng.random() < max(0.02, attrition_risk)),
        })
    return pd.DataFrame(rows)


def city_air_quality(rng: np.random.Generator) -> pd.DataFrame:
    cities = {"Delhi": 140, "Mumbai": 75, "Kolkata": 95, "Bangalore": 55, "Chennai": 60, "Hyderabad": 70}
    dates = pd.date_range("2024-01-01", "2024-12-31", freq="D")
    rows = []
    for city, base in cities.items():
        for day in dates:
            winter = 1 + 0.65 * np.cos(2 * np.pi * (day.dayofyear - 15) / 365)   # winter smog
            monsoon = 0.6 if day.month in (7, 8, 9) else 1.0
            pm25 = max(5.0, base * winter * monsoon * rng.lognormal(0, 0.18))
            if city == "Delhi" and day.month == 11 and 1 <= day.day <= 10:     # post-harvest spike
                pm25 *= rng.uniform(1.8, 2.4)
            pm10 = pm25 * rng.uniform(1.5, 2.1)
            no2 = max(5.0, 18 + 0.15 * pm25 + rng.normal(0, 4))
            aqi = min(500, round(pm25 * 1.8 + rng.normal(0, 6)))
            category = ("Good" if aqi <= 50 else "Satisfactory" if aqi <= 100 else "Moderate" if aqi <= 200
                        else "Poor" if aqi <= 300 else "Very Poor" if aqi <= 400 else "Severe")
            rows.append({
                "date": day.date().isoformat(),
                "city": city,
                "pm2_5": round(pm25, 1),
                "pm10": round(pm10, 1),
                "no2": round(no2, 1),
                "aqi": int(aqi),
                "aqi_category": category,
                "temperature_c": round(float(25 + 8 * np.sin(2 * np.pi * (day.dayofyear - 100) / 365)
                                             + (4 if city in ("Chennai", "Hyderabad") else 0) + rng.normal(0, 2)), 1),
                "humidity_pct": int(np.clip(55 + (25 if day.month in (6, 7, 8, 9) else 0) + rng.normal(0, 8), 15, 100)),
            })
    return pd.DataFrame(rows)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, builder in [
        ("retail_sales.csv", retail_sales),
        ("employee_analytics.csv", employee_analytics),
        ("city_air_quality.csv", city_air_quality),
    ]:
        df = builder(np.random.default_rng(SEED))
        path = OUT / name
        df.to_csv(path, index=False)
        print(f"{name}: {len(df):,} rows x {df.shape[1]} cols ({path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
