# Cases and singles (packaging)

One contract for the Python app and the Rust app. They share `products.db`, so the column names,
the pricing rules and the family rules below must behave the same in both. The numbers in
"Shared examples" are tested in `tests/test_packaging.py`; the Rust tests must give the same answers.

## The model

A case and a single are **two ordinary products** (own barcode, name, row) joined by **one link,
stored on the case row**:

| column | meaning |
|---|---|
| `is_case` = 1 | this row is a case |
| `case_qty` | units of the single in one case (1–9999) |
| `case_product_id` | the single |
| `case_master` | `NULL`/`'single'`: the single is the master (the case is priced from it). `'case'`: the case is the master (the single follows it) |
| `case_price_mode` | when the single is master: `NULL`/`'markup'`, `'pack_discount'`, `'manual'` |
| `pack_discount_pct` | for `'pack_discount'` (0.1 – 99.9) |
| `single_price_mode` | when the case is master: `NULL`/`'follow'`, `'manual'` |
| `single_premium_pct` | for `'follow'` (0 – 500) |

The five last columns are added to an existing `products` table by each app's own migration
(`ALTER TABLE ... ADD COLUMN ... DEFAULT NULL`), so either app can open a file the other made.
Old rows read as "single is master, markup", which is how the app always worked.

## Pricing

Costs are kept to 4 decimals, prices to the cent, rounded half-up on the decimal value.

**Single is master** (case follows the single)
- cost = single cost x units
- `markup` (default): price = cost x (1 + shop case profit %, setting `case_profit_pct`, default 10 %)
- `pack_discount`: price = single price x units x (1 - pct / 100)
- `manual`: price is what was typed and never moves; the cost still follows
- a single with no cost leaves the case alone (`pack_discount` also needs a price)

**Case is master** (single follows the case)
- cost = case cost / units
- `follow`: price = case price / units x (1 + premium / 100)
- `manual`: price is what was typed and never moves; the cost still follows
- a case with no cost leaves the single alone

The master's price comes from its own Product Group markup, like any product. When the master's
cost or price changes (a save, a markup-group change, "recalculate all cases"), what follows it is
recalculated in the same transaction. A single in an alias/variant group is read at its group's
cost and price.

### Shared examples
| case | result |
|---|---|
| single $1.00 / $1.80, 24 units, markup 10 % | case $24.00 / $26.40 |
| same, `pack_discount` 5 % | case $24.00 / $41.04 (saves $2.16 against 24 singles) |
| same, `manual` $39.99 | case $24.00 / $39.99 |
| case $24.00 / $30.00, 24 units, `follow` +20 % | single $1.00 / $1.50 |
| case $25.00 / $30.00, 24 units, `follow` +0 % | single $1.0417 / $1.25 |
| case $24.00 / $30.00, 24 units, `manual` $1.75 | single $1.00 / $1.75 |

## Rules (one master per family, no loops)
- A single follows **at most one** case. A single that follows a case cannot also be the master of
  other cases, and cannot be in an alias or variant group.
- A single that is the master may have several cases (a 6-pack and a case of 24) and may be in an
  alias/variant group.
- A case cannot be a single of another case (no chains), cannot be in an alias/variant group, and
  cannot have its own case.
- A product that already has cases cannot become a case. A linked case cannot be re-linked:
  **unlink** it first (both products stay, with the prices they have).
- Barcodes stay unique across both products; a duplicate saves nothing.

## Stock is one pool, kept on the single
Selling a case takes `case_qty` off the single's stock, whichever side is the master. Stock may go negative
(oversold) on sales and removals; nothing floors it at 0, so refunds and deliveries balance. Turning an
existing product that has stock into a case moves its stock into the single (cases x units) and
logs both movements in `stock_adjustments`.

## Variant-group members
- **Add Case** works on a variant-group member: the case is priced from the group's cost and price
  (not the member's own columns), and follows the group when either changes.
- **Add Single** is refused for a member (a case can't be in a group). Take it out of the group first.
- A single cut from a case **can** join an alias or variant group, but only by handing control over
  (`save_product` kind `join_group`): the **group becomes the master**.
  - the case stops following the single's case-side price: `case_master` -> NULL, the single's
    `single_price_mode` / `single_premium_pct` -> NULL, and the case takes a case mode of the person's
    choice (`markup` by default, `pack_discount`, or `manual`), priced from the group's cost and price;
  - a **variant** group also takes over the single's own stock (it moves into the group's pool, both
    movements logged); an alias group leaves stock on the single;
  - refused if the group has no cost yet or the product doesn't follow a case;
  - `preview_join_group()` returns the before/after for the confirmation without changing anything.
  Any other save that puts a case-follower in a group is refused.
- **A case of a whole variant group** (a mixed case) is made with `add_group_case`: `is_case` = 1,
  `case_variant_group_id` = the group, `case_product_id` NULL. The group is the master (cost x units,
  then the case price mode); selling it takes `case_qty x cases` off the group's shared stock.
- Stock: a member has no stock of its own, so selling or refunding a case of a member moves the
  **group's** shared stock by `case_qty x cases`, logged against the group in `stock_adjustments`.

## Saving
`core/db_products.save_product(product_id, fields, packaging)` saves the product and creates or
changes its pair in one transaction: all or nothing. `packaging` kinds: `add_single` (this product
is, or becomes, a case; a single is created), `add_case` (this product is a single; a case is
created), `pair_edit`, `unlink`.

## Not built yet
- The cashier flow: picking Case or Single after a name search, per-link default, and the search
  mode toggle (Code / Name / Hybrid).
- Rust: the dialog, the pricing module (`case_pricing.rs`), the migration, and the cascade the other
  way. Cost precision beyond cents in the Rust model (the single's cost has 4 decimals).
