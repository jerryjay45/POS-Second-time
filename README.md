# Merchant POS Systems

A full-featured, open-source Point of Sale application for retail businesses, built with Python and PyQt6. Designed for thermal receipt printing, cash-drawer control, and offline-first operation: every till works fully on its own, with no network and no server.

> **This is the final release of the Python version.** Development continues in the Rust port, [merchant-pos-v2](https://github.com/jerryjay45/merchant-pos-v2) (Rust with a Slint interface), where new features will be added: weighted-product support for scales that print price-tag barcodes, and PostgreSQL for multi-PC setups. The Python version is complete as described below and will not get further features. The Rust version reads and writes the same data folder, so a shop can move over gradually; see [For the Rust port](#for-the-rust-port).

> **This project was built entirely with the assistance of [Claude](https://claude.ai), an AI assistant made by Anthropic. All architecture decisions, code, bug fixes, and documentation were produced through a collaborative conversation between the developer and Claude AI.**

---

## Features

### Cashier
- Barcode and name product search, with a **Code / Name / Hybrid** switch; each cashier keeps their own search settings (the gear button)
- Three simultaneous carts
- Quantities as whole numbers **or decimals** (`0.5`, `3.5`), for any product
- Cash, card, and split payment, with live change display and configurable quick-cash buttons
- Quick keys (F1–F8) for your fastest-selling products
- Miscellaneous (unlisted) item entry
- Price check without adding to cart
- Optional quantity editing in the cart (double-click) and low-stock warnings
- Optionally, removing items from the cart needs a supervisor or manager password (Manager → Permissions)
- Opening the drawer with no sale needs a supervisor or manager password, and every no-sale open is logged
- Supervisor menu at the till: paid-out, safe drop, change float, X-report, end of shift
- Thermal receipt printing with configurable copies, and pickup tickets
- Each cashier's sessions are numbered 1, 2, 3 and shown with the cashier's id, for example `C02-0007` (see [Receipt and session numbers](#receipt-and-session-numbers))

### Supervisor
- **Products** — add, edit, delete, search, paged; each product is a **Regular item** or a **Case**
- **Cases and singles** — a case is made of a new single, an existing single, or a whole variant group (a mixed case); see [Cases, item groups and quantities](#cases-item-groups-and-quantities)
- **Item Groups** — alias groups (shared cost, price and discounts) and variant groups (which also share stock): create, edit, and delete, with a paged, searchable list
- Stock tracking, stock adjustment history, and price tag (shelf label) printing
- Stock in or out by units or by case: scan a case barcode in the Stock tab, and the history records the number of cases
- Void and refund processing with reason logging, including partial refunds of decimal quantities
- Reports, transaction history, session reports, X-reports and Z-reports
- **Quick Keys** — assign products to the F1–F8 keys
- Backup status, history, and **Back up now**

### Manager
- All supervisor features, plus:
- **Groups & Discounts** — product groups with profit margins, and two-tier discount levels with minimum quantity thresholds
- **Stock Settings** (stock tracking, low-stock warning) and **Import** from legacy DBF stock files
- **Users** (cashier / supervisor / manager roles) and **Permissions** (for example, requiring a supervisor to remove cart items)
- **Business** details, **Tax & Currency** (GCT), **Checkout & Appearance** (colour theme and till options)
- **Cash Drawer** — float or no float; counted by nobody, the cashier (blind, supervisor confirms) or a supervisor/manager; a refund comes out of the drawer of the shift that pays it
- **Receipt (advanced)** and **Pickup (advanced)** layout editors, and printer configuration with test print
- Backup destinations, schedule and restore
- A **PostgreSQL** settings screen. It only stores the connection details: sync is not implemented in this version (see [Multiple tills](#multiple-tills))

### System
- First-time setup wizard with terminal identity assignment
- Offline-first: fully functional without a network connection
- Four isolated SQLite databases (products, checkout, users, config), in WAL journal mode
- Salted password hashing
- Configurable UI zoom
- Receipts saved as plain-text files as a backup trail
- Colour themes: amber (default), blue, green, high contrast (Manager → Setup → Checkout & Appearance, applied at the next start)
- Verified backups to any number of destinations, and an archiving tool that keeps the sales database small

---

## Cases, item groups and quantities

**Cases and singles.** A case and its single are two ordinary products with their own barcodes, joined by one link. Choose **Case** when adding a product and say what it is made of:

| Made of | Who sets the price |
|---|---|
| A new single | The case: the single is created from it and follows the case's price (optionally plus a premium %, or a typed price) |
| An existing single, or a member of an item group | The single: the case is priced from its cost by the shop's case profit % (Manager → Groups & Discounts, default 10%), a **pack discount** off the single's price, or a typed price |
| A variant group (a mixed case) | The group: the same three price modes, using the group's cost and price |

Selling a case takes its units off the single's stock (or the group's shared stock), voids and refunds put them back, and a cost change on the single reaches its cases. Where each case and single are priced from, and the rules that keep exactly one master per family, are written down in [docs/packaging.md](docs/packaging.md).

**Item groups.** Products in an **alias group** share a cost, price and discounts but keep their own barcode and stock. Products in a **variant group** (flavours, scents, sizes) also share one stock pool. A product that is a single cut from a case can join a group: the group then takes over as master, and a confirmation shows how the case price and stock will change. Deleting a group never deletes its products: they stay, with the cost, price and discounts the group gave them.

**Quantities.** Any product can be sold in whole numbers or decimals, up to three decimal places (`0.5`, `3.5`, `0.125`). Stock, voids, refunds and printed receipts keep decimal quantities exact, and whole numbers behave as they always did. Stock tracking itself is optional (Manager → Inventory → Stock Settings).

---

## Receipt and session numbers

- **Receipts** are numbered with the terminal ID and a counter: `T01-0042`. The terminal ID is set at first-time setup, so receipts from different tills never clash.
- **Sessions** are numbered per cashier, with the cashier's id: `C02-0007` is cashier 2's 7th session. Existing databases are numbered automatically, in the order the sessions were opened, the first time this version starts.

---

## Architecture

```
POS-Second-time/
├── main.py                  # Entry point
├── config.py                # Paths and global constants
├── core/
│   ├── db_products.py       # Products, cases, item groups, stock, discount levels
│   ├── case_pricing.py      # Case and single price rules
│   ├── db_checkout.py       # Receipts, refunds, voids
│   ├── db_users.py          # Users, roles, login sessions and session numbers
│   ├── db_config.py         # Business info, settings, quick keys
│   ├── cash_drawer.py       # Float, counts, paid-outs, safe drops, X-report data
│   ├── cashier_prefs.py     # Each cashier's own search settings
│   └── backup.py            # Backups: snapshot, verify, destinations, retention, restore
├── ui/
│   ├── base_window.py       # Shared window behaviour
│   ├── setup_wizard.py      # First-time setup
│   ├── login_window.py      # Login screen
│   ├── cashier/             # Till, checkout, misc item, price check, search settings
│   ├── supervisor/          # Products, stock, item groups, void/refund, price tags
│   ├── manager/             # Manager settings, receipt and pickup setup, DBF import, backup
│   └── shared/              # Reusable widgets, tab registry, quantity box, theme
├── utils/
│   ├── thermal_printer.py   # Thermal printer driver (raw, ESC/POS, raster)
│   ├── escpos_builder.py    # ESC/POS byte stream builder
│   ├── print_manager.py     # Print routing and receipt dispatch
│   ├── receipt_formatter.py # Plain-text receipt layout
│   ├── receipt_layout.py    # Receipt layout settings
│   ├── pickup_ticket.py     # Pickup ticket layout
│   ├── printer_profiles.py  # Printer profiles and capabilities
│   ├── quantity.py          # Whole and decimal quantities (clean, format, parse)
│   └── ...                  # Currency, calibration sheet, receipt setup import/export
├── tools/
│   └── archive_sales.py     # Move old sales out of the live database (see Archiving)
├── docs/
│   └── packaging.md         # The cases / singles / groups contract shared with the Rust app
├── tests/                   # Unit and dialog tests (see Running the tests)
├── packaging/
│   ├── flatpak/             # Flatpak manifest, desktop file, metainfo
│   └── windows/installer.iss# Inno Setup script (used by GitHub Actions)
├── build_linux.sh           # Native Linux portable build (PyInstaller)
└── build_windows.sh         # Windows build + installer, cross-compiled with Wine
```

**Databases** (stored in the data folder, see [Where your data is stored](#where-your-data-is-stored))

| File | Contents |
|---|---|
| `products.db` | Products, cases, product groups, alias and variant groups, stock, discount levels |
| `checkout.db` | Receipts, receipt items, refunds |
| `users.db` | User accounts, roles, cashier sessions, cash drawer records |
| `config.db` | Business info, settings, quick keys |

---

## Requirements

- Python 3.11 or later
- PyQt6 6.9+

**Optional**
- `dbfread` — DBF stock file import
- `python-escpos` — USB thermal printer support
- `pyserial` — serial (RS-232) thermal printer support
- `pyusb` — USB device access
- `psycopg2-binary` — not used by this version (reserved for the PostgreSQL sync planned for the Rust port); the build scripts still include it

---

## Installation

### Run from source

```bash
git clone https://github.com/jerryjay45/POS-Second-time.git
cd POS-Second-time
python3 -m venv venv
source venv/bin/activate
pip install PyQt6 dbfread python-escpos pyserial pyusb
python3 main.py
```

### Build — Linux (native)

```bash
chmod +x build_linux.sh
./build_linux.sh
# Output: dist/linux/MerchantPOS_Portable/
```

### Build — Windows (cross-compile from Linux via Wine)

```bash
chmod +x build_windows.sh
./build_windows.sh
# Output: dist/windows/MerchantPOS_Portable/
#         dist/windows/MerchantPOS_Setup_v1.0.0.exe  (installer, needs Inno Setup; the script downloads it)
```

The installer creates `C:\MerchantPOS` with write access for all users; the app keeps its data there.

### Build — Flatpak

```bash
flatpak install flathub org.kde.Platform//6.11 org.kde.Sdk//6.11 com.riverbankcomputing.PyQt.BaseApp//6.11
flatpak-builder --user --install --force-clean build-dir packaging/flatpak/com.merchantretail.pos.yml
flatpak run com.merchantretail.pos
```

The Flatpak does not bundle `python-escpos`; thermal printing falls back to plain text there.

### Build — GitHub Actions

The **Package** workflow (`.github/workflows/package.yml`) builds the Windows installer on a Windows runner and a Flatpak bundle. Run it from the Actions tab.

### Updating an existing install

There is no in-app updater yet. Before replacing the program, back up the data folder (see [Where your data is stored](#where-your-data-is-stored)). The databases are upgraded automatically the first time the new version starts.

---

## Running the tests

From the project folder:

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -t .
```

The tests need only PyQt6 and run without a screen. They use a temporary data folder, so they never touch your real data.

---

## Backups

**Manager → Data → Backup** protects your data. Each backup is one zip with a consistent copy of all four databases (safe to take while a till is mid-sale), your receipts and labels, and checksums. It is verified after it is written and again after each copy.

- **Destinations:** any number of folders: a local folder (default `Documents/MerchantPOS Backups`), a USB drive, a network share. A destination that is offline doesn't stop the others.
- **Automatic:** daily at a set time (catches up at the next start-up if the computer was off), when a manager logs out, and before every DBF import (the import waits for it). Automatic backups are skipped when nothing has changed.
- **Keep:** the latest N days plus one per week for M weeks; before-import and before-restore backups are kept separately. Only this terminal's `MerchantPOS_*` backup files are ever deleted.
- **Restore:** Manager only. The file is verified first, a safety backup of the current data is made, the databases are swapped in, and the program closes so you can start it fresh. Receipts and labels are merged, never deleted.
- Settings and history live in `backup/` inside the data folder, outside the databases, so a restore can't change them.
- Backups contain user password hashes and sales data. Keep the destinations as private as the till itself.
- Flatpak: USB drives (`/run/media`) and mounted shares (`/mnt`) are allowed; other folders need `flatpak override --user --filesystem=/path com.merchantretail.pos`.

---

## Archiving old sales

`tools/archive_sales.py` moves old receipts out of the live sales database so it stays small and fast. It is a standalone program: **close the POS on every till first**, then run it.

```bash
python3 tools/archive_sales.py status          # what is in the live file and the archives
python3 tools/archive_sales.py preview         # what WOULD move (changes nothing)
python3 tools/archive_sales.py run             # move it (asks you to confirm)
python3 tools/archive_sales.py find T01-0042   # look a receipt up, live or archived
python3 tools/archive_sales.py restore T01-0042  # bring one back (a late refund)
```

Old receipts are copied to `archive/sales_<year>.db` and checked (row counts and money totals must match) before anything is removed, and a backup of the live file is made first. It keeps the latest 24 months by default (`--keep-months`, never less than 6), never touches receipts with a recent refund or the newest receipt of each terminal, and refuses to run while a session is open. Reports keep working, because the totals of the moved receipts are kept in small summary tables.

---

## Where your data is stored

Databases, receipts and price-tag labels live in a `data/`, `receipts/` and `labels/` folder under one root:

| How you run it | Root folder |
|---|---|
| From source | next to the program files |
| Linux portable build | `~/.local/share/merchantpos` |
| Windows installer | `C:\MerchantPOS` |
| Flatpak | `~/.var/app/com.merchantretail.pos/data/merchantpos` |

Set the `MERCHANTPOS_HOME` environment variable to use a different root. **Back this folder up** before upgrading or moving a terminal.

---

## First-Time Setup

On first launch with no database present, a setup wizard will guide you through:

1. Business name, address, phone, and tax ID
2. Terminal ID — a short unique code for this machine (e.g. `T01`, `MAIN`, `COUNTER2`). Used as a prefix on all receipt numbers (`T01-0001`, `T01-0002`) to prevent collisions across multiple terminals.
3. Tax rate and currency symbol
4. Manager account username and password
5. Printer configuration

All of these can be changed later from the Manager dashboard.

---

## Multiple tills

Each POS computer is a terminal, and **each terminal runs on its own local databases**. Give every terminal a unique Terminal ID at setup so receipt numbers never clash (`T01-0001`, `T02-0001`).

This version does **not** synchronise terminals: products, prices and sales entered on one till do not appear on another. The Manager → Data → PostgreSQL screen stores connection details, but nothing in this version connects to a server. Multi-PC operation on PostgreSQL is planned for the [Rust version](https://github.com/jerryjay45/merchant-pos-v2).

---

## Printer Support

| Connection | How to configure |
|---|---|
| Network (TCP/IP) | Enter IP address, e.g. `192.168.1.100` or `192.168.1.100:9100` |
| Serial (RS-232) | Enter port, e.g. `COM3` (Windows) or `/dev/ttyUSB0` (Linux) |
| USB | Leave blank for auto-detect, or enter `USB001`. Set VID:PID in Advanced if needed. |
| Normal (A4/Letter) | Select from the OS printer list in Manager → Printing → Printer Setup |

The USB VID:PID can be found in Device Manager on Windows or with `lsusb` on Linux. Format: `0416:5011`.

On Linux, the build script installs udev rules for common thermal printer vendor IDs automatically. If your printer is not detected, add its vendor ID to `/etc/udev/rules.d/99-merchantpos-printer.rules`.

---

## DBF Stock Import

The Manager → Data → Import page supports importing products from legacy `.dbf` stock files (dBase III format, commonly used by older POS systems). The file is expected to be named `stock.dbf` (any case) in a folder you select. The folder is remembered for future imports.

Fields imported: product name, barcode, selling price, cost, GCT flag, group, discount levels, and quantity on hand (if stock tracking is enabled).

---

## Roles

| Role | Access |
|---|---|
| Cashier | The till only |
| Supervisor | The till, plus Sales (Reports, Transactions, Void / Refund), Inventory (Products, Stock, Item Groups, Price Tags, Quick Keys), Printer Setup, and a limited Backup view |
| Manager | Everything a supervisor has, plus Groups & Discounts, Stock Settings, the advanced Receipt and Pickup editors, Import, PostgreSQL settings, Users, Permissions, Business, Tax & Currency, Checkout & Appearance, and Cash Drawer |

---

## For the Rust port

The Rust version, [merchant-pos-v2](https://github.com/jerryjay45/merchant-pos-v2), opens the same files, so what it must read and write is written down:

- [docs/packaging.md](docs/packaging.md) is the contract for cases, singles and item groups: the columns, the pricing rules, and shared examples that both apps' tests must agree on.
- **Session numbers:** `sessions.cashier_seq` is each cashier's own count (unique with `user_id`); the shown number is `C<cashier id>-<count>`. Older rows are numbered by id order.
- **Decimal quantities:** `receipt_items.quantity`, refund quantities, `products.stock`, variant group stock and `stock_adjustments.qty_change` can hold decimals. They are kept to three places; a whole number is stored as an integer. The columns still have integer affinity, which SQLite stores as a real number when needed.
- **Archives:** `archive/sales_<year>.db` files and the `sales_daily`, `sales_monthly_items` and `sales_daily_refunds` summary tables in `checkout.db` are written by `tools/archive_sales.py`; reports read the summaries.
- The Python app's test suite doubles as a behaviour specification: `tests/test_packaging.py`, `tests/test_session_numbers.py` and `tests/test_decimal_quantities.py` hold the exact expected numbers.

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**.

This is required because the application uses **PyQt6**, which is itself licensed under GPL-3.0. Any application that distributes PyQt6 must also be GPL-3.0 licensed (or hold a commercial PyQt6 license from Riverbank Computing).

You are free to:
- Use, study, and modify the source code
- Distribute the application
- Build on this project

Under the condition that:
- Any distributed version (modified or unmodified) must also be released under GPL-3.0
- The source code must be made available to anyone who receives the binary

See [LICENSE](LICENSE) for the full license text, or visit [gnu.org/licenses/gpl-3.0](https://www.gnu.org/licenses/gpl-3.0.html).

> If you need to distribute a closed-source version of this software, you must purchase a commercial PyQt6 license from [Riverbank Computing](https://riverbankcomputing.com/commercial/pyqt).

---

## Built with AI

This project was designed and written with the assistance of **Claude**, an AI assistant made by Anthropic. The development process involved an extended conversation covering:

- Architecture design and database schema
- Feature implementation across all modules
- Bug diagnosis and fixing
- Multi-terminal receipt number strategy
- Printer driver implementation (thermal, serial, USB, A4)
- Build system (Linux and Windows cross-compile scripts)
- Cases, item groups, decimal quantities and per-cashier sessions, with their tests
- License selection

The human developer provided the domain knowledge, requirements, testing feedback, and direction. Claude provided the code, architectural reasoning, and technical implementation.

This README was also written by Claude.

---

## Contributing

This project is maintained by one person and **pull requests are not accepted and will not be read**, so please don't spend time on them.

You are welcome to copy the code, fork the repository, or start your own version under the terms of the GPL-3.0 license (see [License](#license)).

---

## Acknowledgements

- [PyQt6](https://riverbankcomputing.com/software/pyqt/) — Qt6 bindings for Python
- [dbfread](https://github.com/olemb/dbfread) — DBF file reader
- [python-escpos](https://github.com/python-escpos/python-escpos) — ESC/POS thermal printer library
- [PyInstaller](https://pyinstaller.org/) — Python application bundler
- [Claude by Anthropic](https://claude.ai) — AI assistant used throughout development
