#!/usr/bin/env python3
"""
FoodHub Sales & Nutrition Dashboard (Python)
Reads live data from foodhub.db using sqlite3 + pandas, serves an interactive
web dashboard, prints CLI summaries, and exports static HTML or Matplotlib PNG.

Usage:
  python3 dashboard.py                 # Start local web dashboard on http://127.0.0.1:8050
  python3 dashboard.py --summary       # Print Sales & Nutrition summary in terminal
  python3 dashboard.py --export-png    # Save 2x2 Matplotlib chart PNG (dashboard_charts.png)
  python3 dashboard.py --export-html   # Save standalone HTML report (dashboard_report.html)
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pandas as pd

BKK_TZ = timezone(timedelta(hours=7))
DEFAULT_DB = Path(__file__).resolve().parent / "foodhub.db"

CATEGORY_LABELS = {
    "spicy": "เมนูเผ็ด/ยำ",
    "soup": "แกง/ต้ม",
    "stir": "ผัด/เส้น",
    "dessert": "ของหวาน/เครื่องดื่ม",
}


def parse_grams(val: Any) -> int:
    if val is None:
        return 0
    s = str(val).lower().replace("g", "").strip()
    try:
        return int(float(s))
    except ValueError:
        return 0


def load_analytics(db_path: Path) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    with sqlite3.connect(db_path) as conn:
        products_df = pd.read_sql_query(
            """
            SELECT id, name, description, category, price, badge_text,
                   calories, protein, carbs, fat, is_available
            FROM products
            ORDER BY id
            """,
            conn,
        )
        orders_df = pd.read_sql_query(
            """
            SELECT o.id, o.user_id, u.name AS user_name, o.total_price,
                   o.status, o.created_at
            FROM orders o
            LEFT JOIN users u ON o.user_id = u.id
            ORDER BY o.created_at
            """,
            conn,
        )
        items_df = pd.read_sql_query(
            """
            SELECT oi.id, oi.order_id, oi.product_id, oi.product_name,
                   oi.unit_price, oi.quantity,
                   p.category, p.calories, p.protein, p.carbs, p.fat
            FROM order_items oi
            LEFT JOIN products p ON oi.product_id = p.id
            ORDER BY oi.order_id, oi.id
            """,
            conn,
        )

    # Parse nutrition grams
    for df in (products_df, items_df):
        for col in ("protein", "carbs", "fat"):
            df[f"{col}_g"] = df[col].map(parse_grams)

    items_df["line_revenue"] = items_df["unit_price"] * items_df["quantity"]
    items_df["line_calories"] = items_df["calories"].fillna(0) * items_df["quantity"]
    items_df["line_protein_g"] = items_df["protein_g"] * items_df["quantity"]
    items_df["line_carbs_g"] = items_df["carbs_g"] * items_df["quantity"]
    items_df["line_fat_g"] = items_df["fat_g"] * items_df["quantity"]

    # Convert order timestamps to Asia/Bangkok (UTC+7)
    def to_bkk(ts: str) -> datetime:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(BKK_TZ)

    orders_list: list[dict[str, Any]] = []
    for _, row in orders_df.iterrows():
        oid = int(row["id"])
        o_items = items_df[items_df["order_id"] == oid]
        dt_bkk = to_bkk(row["created_at"])
        orders_list.append(
            {
                "id": oid,
                "user_id": int(row["user_id"]),
                "user_name": row["user_name"] or f"User #{row['user_id']}",
                "total_price": int(row["total_price"]),
                "status": row["status"],
                "created_at_bkk": dt_bkk.strftime("%Y-%m-%d %H:%M"),
                "date_bkk": dt_bkk.strftime("%Y-%m-%d"),
                "hour_bkk": dt_bkk.hour,
                "items_count": int(o_items["quantity"].sum()),
                "total_calories": int(o_items["line_calories"].sum()),
                "total_protein_g": int(o_items["line_protein_g"].sum()),
                "total_carbs_g": int(o_items["line_carbs_g"].sum()),
                "total_fat_g": int(o_items["line_fat_g"].sum()),
                "items": [
                    {
                        "product_id": int(r["product_id"]),
                        "product_name": r["product_name"],
                        "quantity": int(r["quantity"]),
                        "unit_price": int(r["unit_price"]),
                        "calories": int(r["calories"]),
                    }
                    for _, r in o_items.iterrows()
                ],
            }
        )

    # Product sales & nutrition summary
    sales_by_prod = (
        items_df.groupby("product_id", as_index=False)
        .agg(
            qty_sold=("quantity", "sum"),
            revenue=("line_revenue", "sum"),
            orders_count=("order_id", "nunique"),
        )
        if not items_df.empty
        else pd.DataFrame(columns=["product_id", "qty_sold", "revenue", "orders_count"])
    )
    prod_merged = products_df.merge(
        sales_by_prod, left_on="id", right_on="product_id", how="left"
    )
    prod_merged[["qty_sold", "revenue", "orders_count"]] = (
        prod_merged[["qty_sold", "revenue", "orders_count"]].fillna(0).astype(int)
    )
    prod_merged = prod_merged.sort_values(
        by=["revenue", "qty_sold", "calories"], ascending=[False, False, False]
    )

    menu_stats = [
        {
            "id": int(r["id"]),
            "name": r["name"],
            "category": r["category"],
            "category_label": CATEGORY_LABELS.get(r["category"], r["category"]),
            "price": int(r["price"]),
            "badge_text": r["badge_text"],
            "calories": int(r["calories"]),
            "protein_g": int(r["protein_g"]),
            "carbs_g": int(r["carbs_g"]),
            "fat_g": int(r["fat_g"]),
            "qty_sold": int(r["qty_sold"]),
            "revenue": int(r["revenue"]),
            "orders_count": int(r["orders_count"]),
        }
        for _, r in prod_merged.iterrows()
    ]

    # Hourly distribution (0-23 BKK)
    hourly_map = {h: {"hour": h, "label": f"{h:02d}:00", "orders": 0, "revenue": 0, "calories": 0} for h in range(24)}
    for o in orders_list:
        h = o["hour_bkk"]
        hourly_map[h]["orders"] += 1
        hourly_map[h]["revenue"] += o["total_price"]
        hourly_map[h]["calories"] += o["total_calories"]

    # KPIs
    total_orders = len(orders_list)
    total_revenue = sum(o["total_price"] for o in orders_list)
    total_items_sold = sum(o["items_count"] for o in orders_list)
    total_calories = sum(o["total_calories"] for o in orders_list)
    total_protein = sum(o["total_protein_g"] for o in orders_list)
    total_carbs = sum(o["total_carbs_g"] for o in orders_list)
    total_fat = sum(o["total_fat_g"] for o in orders_list)

    peak_hour_entry = max(
        hourly_map.values(),
        key=lambda x: (x["orders"], x["revenue"]),
    )

    kpis = {
        "total_revenue": total_revenue,
        "total_orders": total_orders,
        "avg_order_value": round(total_revenue / total_orders, 2) if total_orders else 0,
        "total_items_sold": total_items_sold,
        "avg_items_per_order": round(total_items_sold / total_orders, 2) if total_orders else 0,
        "avg_calories_per_order": round(total_calories / total_orders, 1) if total_orders else 0,
        "avg_calories_per_dish_sold": round(total_calories / total_items_sold, 1) if total_items_sold else 0,
        "catalog_avg_calories": round(float(products_df["calories"].mean()), 1) if not products_df.empty else 0,
        "avg_protein_per_order": round(total_protein / total_orders, 1) if total_orders else 0,
        "avg_carbs_per_order": round(total_carbs / total_orders, 1) if total_orders else 0,
        "avg_fat_per_order": round(total_fat / total_orders, 1) if total_orders else 0,
        "total_protein_g": total_protein,
        "total_carbs_g": total_carbs,
        "total_fat_g": total_fat,
        "peak_hour": peak_hour_entry["label"] if peak_hour_entry["orders"] > 0 else "-",
        "peak_hour_orders": peak_hour_entry["orders"],
        "peak_hour_revenue": peak_hour_entry["revenue"],
        "unique_customers": len({o["user_id"] for o in orders_list}),
        "sold_menu_count": sum(1 for m in menu_stats if m["qty_sold"] > 0),
        "total_menu_count": len(menu_stats),
    }

    return {
        "generated_at": datetime.now(BKK_TZ).strftime("%Y-%m-%d %H:%M:%S +07:00"),
        "db_path": str(db_path),
        "kpis": kpis,
        "menus": menu_stats,
        "hourly": list(hourly_map.values()),
        "orders": orders_list,
    }


def print_summary(data: dict[str, Any]) -> None:
    k = data["kpis"]
    print("=" * 64)
    print("  FoodHub Sales & Nutrition Summary (Asia/Bangkok UTC+7)")
    print("=" * 64)
    print(f"  Total Revenue          : ฿{k['total_revenue']:,}")
    print(f"  Total Orders           : {k['total_orders']} orders ({k['unique_customers']} customers)")
    print(f"  Avg Order Value (AOV)  : ฿{k['avg_order_value']:,.2f}")
    print(f"  Total Dishes Sold      : {k['total_items_sold']} dishes ({k['avg_items_per_order']} dishes/order)")
    print(f"  Peak Hour (UTC+7)      : {k['peak_hour']} ({k['peak_hour_orders']} orders, ฿{k['peak_hour_revenue']:,})")
    print("-" * 64)
    print(f"  Avg Calories / Order   : {k['avg_calories_per_order']:.1f} kcal")
    print(f"  Avg Calories / Dish    : {k['avg_calories_per_dish_sold']:.1f} kcal (catalog avg: {k['catalog_avg_calories']:.1f} kcal)")
    print(f"  Avg Macros / Order     : P {k['avg_protein_per_order']}g | C {k['avg_carbs_per_order']}g | F {k['avg_fat_per_order']}g")
    print("-" * 64)
    print("  Best-Selling Menus:")
    for m in data["menus"]:
        if m["qty_sold"] > 0:
            print(f"    - {m['name']:<24} {m['qty_sold']} จาน | ฿{m['revenue']:>4,} | {m['calories']} kcal (P:{m['protein_g']}g C:{m['carbs_g']}g F:{m['fat_g']}g)")
    unsold = [m["name"] for m in data["menus"] if m["qty_sold"] == 0]
    if unsold:
        print(f"  Unsold Menus ({len(unsold)}/{k['total_menu_count']}): {', '.join(unsold)}")
    print("=" * 64)


def export_png(data: dict[str, Any], out_path: Path) -> Path:
    mpl_cache = Path(tempfile.gettempdir()) / "mpl_foodhub_cache"
    mpl_cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(mpl_cache))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    # Pick a Thai-capable font that renders combining marks cleanly in Matplotlib's FreeType engine
    # (Thonburi relies on Apple AAT/GPOS shaping and causes shifted Thai vowels/tone marks in Matplotlib)
    preferred_fonts = ["Tahoma", "Sarabun", "Sukhumvit Set", "Noto Sans Thai", "Ayuthaya", "DejaVu Sans"]
    available = {f.name for f in font_manager.fontManager.ttflist}
    for fname in preferred_fonts:
        if fname in available:
            plt.rcParams["font.family"] = fname
            break
    plt.rcParams["axes.unicode_minus"] = False

    fig, axes = plt.subplots(2, 2, figsize=(13, 8.5), dpi=150)
    fig.patch.set_facecolor("#0f172a")
    fig.suptitle(
        f"FoodHub Sales & Nutrition Dashboard  |  Revenue ฿{data['kpis']['total_revenue']:,}  |  Avg {data['kpis']['avg_calories_per_order']:.0f} kcal/order",
        color="#f8fafc",
        fontsize=14,
        fontweight="bold",
        y=0.97,
    )

    def style_ax(ax, title: str):
        ax.set_facecolor("#1e293b")
        ax.set_title(title, color="#f8fafc", fontsize=11, fontweight="bold", pad=10)
        ax.tick_params(colors="#cbd5e1", labelsize=9)
        for spine in ax.spines.values():
            spine.set_color("#334155")
        ax.grid(axis="y", color="#334155", linestyle="--", alpha=0.4)

    # 1. Best-selling menus (revenue)
    ax1 = axes[0, 0]
    sold = [m for m in data["menus"] if m["qty_sold"] > 0]
    names = [m["name"] for m in sold][::-1]
    revs = [m["revenue"] for m in sold][::-1]
    qtys = [m["qty_sold"] for m in sold][::-1]
    bars = ax1.barh(names, revs, color=["#38bdf8", "#34d399", "#f59e0b"][: len(names)][::-1], height=0.55)
    style_ax(ax1, "เมนูขายดี (ยอดขาย ฿ และจำนวนจาน)")
    ax1.grid(axis="x", color="#334155", linestyle="--", alpha=0.4)
    ax1.grid(axis="y", visible=False)
    for bar, q, r in zip(bars, qtys, revs):
        ax1.text(bar.get_width() + 12, bar.get_y() + bar.get_height() / 2, f"฿{r:,} ({q} จาน)", va="center", color="#f8fafc", fontsize=9)
    ax1.set_xlim(0, max(revs, default=100) * 1.28)

    # 2. Peak ordering hours (UTC+7)
    ax2 = axes[0, 1]
    active_hours = [h for h in data["hourly"] if 10 <= h["hour"] <= 22]
    h_labels = [h["label"] for h in active_hours]
    h_orders = [h["orders"] for h in active_hours]
    colors = ["#f97316" if o == max(h_orders) and o > 0 else "#60a5fa" for o in h_orders]
    ax2.bar(h_labels, h_orders, color=colors, width=0.6)
    style_ax(ax2, "ช่วงเวลาที่ลูกค้าสั่งซื้อ (เวลาไทย UTC+7)")
    ax2.set_ylabel("จำนวนออเดอร์", color="#cbd5e1", fontsize=9)
    ax2.tick_params(axis="x", rotation=45)
    ax2.set_yticks(range(0, max(h_orders, default=1) + 2))

    # 3. Calories per order vs average
    ax3 = axes[1, 0]
    o_labels = [f"#{o['id']}\n({o['created_at_bkk'][5:10]})" for o in data["orders"]]
    o_cals = [o["total_calories"] for o in data["orders"]]
    ax3.bar(o_labels, o_cals, color="#a78bfa", width=0.5)
    avg_cal = data["kpis"]["avg_calories_per_order"]
    ax3.axhline(avg_cal, color="#fbbf24", linestyle="--", linewidth=1.8, label=f"เฉลี่ย {avg_cal:.0f} kcal")
    style_ax(ax3, "แคลอรีรวมต่อออเดอร์ (kcal)")
    ax3.legend(facecolor="#0f172a", edgecolor="#334155", labelcolor="#fbbf24", fontsize=9)
    for i, c in enumerate(o_cals):
        ax3.text(i, c + 35, f"{c:,}", ha="center", color="#f8fafc", fontsize=9)
    ax3.set_ylim(0, max(o_cals, default=500) * 1.18)

    # 4. All menu calories & protein comparison
    ax4 = axes[1, 1]
    all_menus = sorted(data["menus"], key=lambda m: m["calories"])
    m_names = [m["name"] for m in all_menus]
    m_cals = [m["calories"] for m in all_menus]
    m_colors = ["#34d399" if m["qty_sold"] > 0 else "#64748b" for m in all_menus]
    ax4.barh(m_names, m_cals, color=m_colors, height=0.6)
    style_ax(ax4, "แคลอรี่ทุกเมนู (เขียว = มีคนสั่งแล้ว, เทา = ยังไม่มียอด)")
    ax4.grid(axis="x", color="#334155", linestyle="--", alpha=0.4)
    ax4.grid(axis="y", visible=False)
    for i, m in enumerate(all_menus):
        ax4.text(m["calories"] + 10, i, f"{m['calories']} kcal | P:{m['protein_g']}g", va="center", color="#e2e8f0", fontsize=8)
    ax4.set_xlim(0, max(m_cals, default=500) * 1.32)

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(out_path, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_path


def render_html(data: dict[str, Any], live_mode: bool = False) -> str:
    payload_json = json.dumps(data, ensure_ascii=False)
    refresh_btn = (
        '<button onclick="refreshLive()" class="px-3 py-1.5 rounded-lg text-xs font-medium bg-sky-500/20 text-sky-300 border border-sky-500/30 hover:bg-sky-500/30 transition">↻ รีเฟรชจาก foodhub.db</button>'
        if live_mode
        else '<span class="px-2.5 py-1 rounded-md text-xs bg-slate-800 text-slate-400 border border-slate-700">Static Snapshot</span>'
    )
    return f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>FoodHub Sales &amp; Nutrition Dashboard</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Thonburi", "Segoe UI", Roboto, sans-serif; }}
  </style>
</head>
<body class="bg-slate-950 text-slate-100 min-h-screen p-5 md:p-8">
  <div class="max-w-6xl mx-auto space-y-6">
    <header class="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
      <div>
        <h1 class="text-2xl font-bold tracking-tight text-white">FoodHub Sales &amp; Nutrition Dashboard</h1>
        <p class="text-xs text-slate-400 mt-1">แหล่งข้อมูล: <code class="text-sky-400">foodhub.db</code> · เวลาไทย (UTC+7) · อัปเดตเมื่อ <span id="updatedAt"></span></p>
      </div>
      <div class="flex items-center gap-2">
        {refresh_btn}
      </div>
    </header>

    <section id="kpis" class="grid grid-cols-2 md:grid-cols-4 gap-4"></section>

    <section class="grid grid-cols-1 lg:grid-cols-2 gap-5">
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5">
        <div class="flex items-center justify-between mb-4">
          <h2 class="font-semibold text-sm text-white">เมนูขายดี (Best-Selling Menus)</h2>
          <div class="flex gap-1 text-xs">
            <button id="btnRev" onclick="setMetric('revenue')" class="px-2.5 py-1 rounded bg-sky-500 text-slate-950 font-medium">ยอดขาย (฿)</button>
            <button id="btnQty" onclick="setMetric('qty_sold')" class="px-2.5 py-1 rounded bg-slate-800 text-slate-300">จำนวนจาน</button>
          </div>
        </div>
        <div id="bestSellers" class="space-y-3"></div>
      </div>

      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5">
        <div class="flex items-center justify-between mb-4">
          <h2 class="font-semibold text-sm text-white">ช่วงเวลาที่คนสั่งเยอะที่สุด (UTC+7)</h2>
          <span class="text-xs text-amber-400" id="peakBadge"></span>
        </div>
        <div id="hourlyChart" class="w-full"></div>
      </div>
    </section>

    <section class="grid grid-cols-1 lg:grid-cols-2 gap-5">
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5">
        <h2 class="font-semibold text-sm text-white mb-4">แคลอรีและสารอาหารต่อออเดอร์</h2>
        <div id="orderCalChart" class="space-y-3"></div>
      </div>

      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5">
        <div class="flex items-center justify-between mb-4">
          <h2 class="font-semibold text-sm text-white">โภชนาการเมนูทั้งหมดในระบบ</h2>
          <select id="catFilter" onchange="renderMenuTable()" class="bg-slate-800 border border-slate-700 text-xs rounded-lg px-2.5 py-1 text-slate-200">
            <option value="all">ทุกหมวดหมู่</option>
            <option value="spicy">เมนูเผ็ด/ยำ</option>
            <option value="soup">แกง/ต้ม</option>
            <option value="stir">ผัด/เส้น</option>
            <option value="dessert">ของหวาน/เครื่องดื่ม</option>
          </select>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-xs text-left">
            <thead class="text-slate-400 border-b border-slate-800">
              <tr>
                <th class="py-2">เมนู</th>
                <th class="py-2 text-right">ราคา</th>
                <th class="py-2 text-right">kcal</th>
                <th class="py-2 text-right">P / C / F (g)</th>
                <th class="py-2 text-right">ขายแล้ว</th>
              </tr>
            </thead>
            <tbody id="menuTable" class="divide-y divide-slate-800/70"></tbody>
          </table>
        </div>
      </div>
    </section>
  </div>

  <script>
    let DATA = {payload_json};
    let metric = 'revenue';

    function setMetric(m) {{
      metric = m;
      document.getElementById('btnRev').className = m === 'revenue' ? 'px-2.5 py-1 rounded bg-sky-500 text-slate-950 font-medium' : 'px-2.5 py-1 rounded bg-slate-800 text-slate-300';
      document.getElementById('btnQty').className = m === 'qty_sold' ? 'px-2.5 py-1 rounded bg-sky-500 text-slate-950 font-medium' : 'px-2.5 py-1 rounded bg-slate-800 text-slate-300';
      renderBestSellers();
    }}

    function renderAll() {{
      const k = DATA.kpis;
      document.getElementById('updatedAt').textContent = DATA.generated_at;
      document.getElementById('peakBadge').textContent = `Peak: ${{k.peak_hour}} (${{k.peak_hour_orders}} ออเดอร์)`;

      const cards = [
        {{ label: 'ยอดขายรวม', val: `฿${{k.total_revenue.toLocaleString()}}`, sub: `${{k.total_orders}} ออเดอร์ · AOV ฿${{k.avg_order_value}}` }},
        {{ label: 'เฉลี่ยแคลอรี / ออเดอร์', val: `${{k.avg_calories_per_order}} kcal`, sub: `เฉลี่ย ${{k.avg_calories_per_dish_sold}} kcal/จาน` }},
        {{ label: 'ช่วงเวลาพีคสุด', val: k.peak_hour, sub: `${{k.peak_hour_orders}} ออเดอร์ · ฿${{k.peak_hour_revenue.toLocaleString()}}` }},
        {{ label: 'เฉลี่ยโปรตีน / ออเดอร์', val: `${{k.avg_protein_per_order}} g`, sub: `C: ${{k.avg_carbs_per_order}}g · F: ${{k.avg_fat_per_order}}g` }},
      ];
      document.getElementById('kpis').innerHTML = cards.map(c => `
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <div class="text-xs text-slate-400">${{c.label}}</div>
          <div class="text-2xl font-bold text-white mt-1 tabular-nums">${{c.val}}</div>
          <div class="text-xs text-slate-400 mt-1">${{c.sub}}</div>
        </div>
      `).join('');

      renderBestSellers();
      renderHourly();
      renderOrderCalories();
      renderMenuTable();
    }}

    function renderBestSellers() {{
      const sold = DATA.menus.filter(m => m.qty_sold > 0);
      const maxVal = Math.max(...sold.map(m => m[metric]), 1);
      const colors = ['bg-sky-400', 'bg-emerald-400', 'bg-amber-400', 'bg-violet-400'];
      document.getElementById('bestSellers').innerHTML = sold.map((m, i) => {{
        const pct = Math.round((m[metric] / maxVal) * 100);
        const valText = metric === 'revenue' ? `฿${{m.revenue.toLocaleString()}} (${{m.qty_sold}} จาน)` : `${{m.qty_sold}} จาน (฿${{m.revenue.toLocaleString()}})`;
        return `
          <div>
            <div class="flex justify-between text-xs mb-1">
              <span class="font-medium text-slate-200">${{i + 1}}. ${{m.name}} <span class="text-slate-500">(${{m.calories}} kcal)</span></span>
              <span class="tabular-nums text-slate-300">${{valText}}</span>
            </div>
            <div class="h-2.5 bg-slate-800 rounded-full overflow-hidden">
              <div class="h-full ${{colors[i % colors.length]}} rounded-full" style="width:${{pct}}%"></div>
            </div>
          </div>
        `;
      }}).join('') + `<p class="text-xs text-slate-500 pt-2 border-t border-slate-800">อีก ${{DATA.kpis.total_menu_count - DATA.kpis.sold_menu_count}} เมนูในร้านยังไม่มียอดสั่งซื้อ</p>`;
    }}

    function renderHourly() {{
      const hours = DATA.hourly.filter(h => h.hour >= 10 && h.hour <= 22);
      const maxO = Math.max(...hours.map(h => h.orders), 1);
      document.getElementById('hourlyChart').innerHTML = `
        <div class="flex items-end gap-1.5 h-44 pt-4">
          ${{hours.map(h => {{
            const pct = h.orders ? Math.max(18, Math.round((h.orders / maxO) * 100)) : 4;
            const isPeak = h.orders === maxO && h.orders > 0;
            return `
              <div class="flex-1 flex flex-col items-center gap-1 h-full justify-end" title="${{h.label}} · ${{h.orders}} ออเดอร์ · ฿${{h.revenue}}">
                <span class="text-[11px] tabular-nums ${{isPeak ? 'text-amber-400 font-bold' : 'text-slate-400'}}">${{h.orders || ''}}</span>
                <div class="w-full rounded-t ${{isPeak ? 'bg-amber-400' : h.orders ? 'bg-sky-400' : 'bg-slate-800'}}" style="height:${{pct}}%"></div>
                <span class="text-[10px] text-slate-400">${{String(h.hour).padStart(2,'0')}}</span>
              </div>
            `;
          }}).join('')}}
        </div>
      `;
    }}

    function renderOrderCalories() {{
      const maxCal = Math.max(...DATA.orders.map(o => o.total_calories), 1);
      document.getElementById('orderCalChart').innerHTML = DATA.orders.map(o => {{
        const pct = Math.round((o.total_calories / maxCal) * 100);
        return `
          <div class="p-3 rounded-lg bg-slate-800/50 border border-slate-800">
            <div class="flex justify-between text-xs mb-1.5">
              <span class="font-medium text-slate-200">Order #${{o.id}} · ${{o.user_name}} <span class="text-slate-400">(${{o.created_at_bkk}})</span></span>
              <span class="tabular-nums font-semibold text-violet-300">${{o.total_calories.toLocaleString()}} kcal · ฿${{o.total_price}}</span>
            </div>
            <div class="h-2 bg-slate-800 rounded-full overflow-hidden mb-1.5">
              <div class="h-full bg-violet-400 rounded-full" style="width:${{pct}}%"></div>
            </div>
            <div class="flex justify-between text-[11px] text-slate-400">
              <span>${{o.items.map(i => `${{i.product_name}} ×${{i.quantity}}`).join(', ')}}</span>
              <span class="tabular-nums">P:${{o.total_protein_g}}g · C:${{o.total_carbs_g}}g · F:${{o.total_fat_g}}g</span>
            </div>
          </div>
        `;
      }}).join('');
    }}

    function renderMenuTable() {{
      const cat = document.getElementById('catFilter').value;
      const rows = DATA.menus.filter(m => cat === 'all' || m.category === cat);
      document.getElementById('menuTable').innerHTML = rows.map(m => `
        <tr class="hover:bg-slate-800/40">
          <td class="py-2 font-medium text-slate-200">${{m.name}} <span class="text-slate-500">(${{m.category_label}})</span></td>
          <td class="py-2 text-right tabular-nums">฿${{m.price}}</td>
          <td class="py-2 text-right tabular-nums">${{m.calories}}</td>
          <td class="py-2 text-right tabular-nums text-slate-400">${{m.protein_g}} / ${{m.carbs_g}} / ${{m.fat_g}}</td>
          <td class="py-2 text-right tabular-nums ${{m.qty_sold > 0 ? 'text-emerald-400 font-semibold' : 'text-slate-500'}}">${{m.qty_sold > 0 ? m.qty_sold + ' จาน' : 'ยังไม่มียอด'}}</td>
        </tr>
      `).join('');
    }}

    async function refreshLive() {{
      const res = await fetch('/api/data');
      DATA = await res.json();
      renderAll();
    }}

    renderAll();
  </script>
</body>
</html>"""


def serve_dashboard(db_path: Path, host: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/api/data":
                payload = json.dumps(load_analytics(db_path), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            elif self.path in ("/", "/index.html"):
                html = render_html(load_analytics(db_path), live_mode=True).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            else:
                self.send_error(404, "Not Found")

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer((host, port), Handler)
    print(f"FoodHub Sales & Nutrition Dashboard running at http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="FoodHub Sales & Nutrition Dashboard")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to foodhub.db")
    parser.add_argument("--summary", action="store_true", help="Print CLI summary and exit")
    parser.add_argument("--export-png", nargs="?", const="dashboard_charts.png", help="Export Matplotlib PNG chart")
    parser.add_argument("--export-html", nargs="?", const="dashboard_report.html", help="Export standalone HTML report")
    parser.add_argument("--host", default="127.0.0.1", help="Host for web server")
    parser.add_argument("--port", type=int, default=8050, help="Port for web server")
    args = parser.parse_args()

    data = load_analytics(args.db)

    did_action = False
    if args.summary:
        print_summary(data)
        did_action = True
    if args.export_png:
        out = export_png(data, Path(args.export_png))
        print(f"Saved Matplotlib PNG chart -> {out.resolve()}")
        did_action = True
    if args.export_html:
        out = Path(args.export_html)
        out.write_text(render_html(data, live_mode=False), encoding="utf-8")
        print(f"Saved standalone HTML dashboard -> {out.resolve()}")
        did_action = True

    if not did_action:
        print_summary(data)
        serve_dashboard(args.db, args.host, args.port)


if __name__ == "__main__":
    main()
