# FoodHub Sales & Nutrition Dashboard

A Python-based analytics and visualization tool for `foodhub.db` that tracks sales performance, peak ordering hours (in `Asia/Bangkok` UTC+7), and nutritional metrics (calories and macronutrients per order and per menu item).

## Features

- **Sales Analytics**: Total revenue, order count, average order value (AOV), best-selling menus by revenue or quantity, and unsold menu tracking.
- **Peak Ordering Hours**: Hourly order and revenue distribution converted from UTC to Thailand local time (`UTC+7`).
- **Nutrition Analytics**: Average calories per order and per dish sold, macronutrient averages (protein, carbs, fat), per-order calorie breakdowns, and a filterable full-menu nutrition catalog.
- **Multiple Output Modes**:
  - **Live Web Dashboard**: Local HTTP server with an interactive UI and live `/api/data` JSON endpoint reading directly from `foodhub.db`.
  - **CLI Summary**: Quick terminal overview of key sales and nutrition KPIs.
  - **Matplotlib PNG Export**: 2×2 high-DPI summary chart (`dashboard_charts.png`).
  - **Standalone HTML Export**: Self-contained HTML snapshot (`dashboard_report.html`).

## Project Structure

```text
foodhubdata/
├── foodhub.db              # SQLite database (users, products, orders, order_items, etc.)
├── dashboard.py            # Main Python analytics script and local web dashboard server
├── dashboard_charts.png    # Generated 2x2 Matplotlib chart image
├── dashboard_report.html   # Generated standalone HTML dashboard snapshot
└── README.md               # Project documentation
```

## Requirements

- Python 3.10+
- `pandas`
- `matplotlib` (only required when using `--export-png`)

Standard library modules (`sqlite3`, `http.server`, `json`, `argparse`, `datetime`) power the database queries and web server—no extra web framework is required.

## Usage

### 1. Start the Live Web Dashboard (Default)

Prints a terminal summary and starts a local web server at `http://127.0.0.1:8050`:

```bash
python3 dashboard.py
```

Click the refresh button in the UI (or query `GET /api/data`) anytime new orders are added to `foodhub.db`.

### 2. Print CLI Summary Only

```bash
python3 dashboard.py --summary
```

### 3. Export Static Reports (PNG & HTML)

```bash
# Export 2x2 Matplotlib chart
python3 dashboard.py --export-png dashboard_charts.png

# Export standalone HTML snapshot
python3 dashboard.py --export-html dashboard_report.html

# Run all outputs together
python3 dashboard.py --summary --export-png dashboard_charts.png --export-html dashboard_report.html
```

## CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--db <path>` | `./foodhub.db` | Path to the SQLite database file |
| `--summary` | `False` | Print the Sales & Nutrition summary to stdout and exit |
| `--export-png [path]` | `dashboard_charts.png` | Render and save the 2×2 Matplotlib chart PNG |
| `--export-html [path]` | `dashboard_report.html` | Generate and save a standalone HTML dashboard report |
| `--host <host>` | `127.0.0.1` | Host address for the local web server |
| `--port <port>` | `8050` | Port number for the local web server |

## Database Tables Used

- **`products`**: Menu catalog including category, price, calories, protein, carbs, and fat.
- **`orders`**: Order headers with `user_id`, `total_price`, `status`, and UTC `created_at` timestamps.
- **`order_items`**: Line items linking orders to products with `unit_price` and `quantity`.
- **`users`**: Customer profiles linked to orders.
