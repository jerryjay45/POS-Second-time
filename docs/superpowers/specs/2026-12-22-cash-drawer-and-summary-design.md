# Cash drawer, refunds and summary slip: design

Date: 2026-12-22. Applies to the Python app (POS-Second-time). Implemented in the commit that adds this file.

## Intent

A shop should be able to cash up a shift from the printed summary, and each drawer's
figures should match the money that drawer actually handled.

## Goals

- Support a float or no float.
- Offer cashier counting as a shop-wide option.
- Charge a refund to the shift that pays it out.
- Put payments, refunds, voids and cash removals on the summary slip.

## Not included

- Counting by note and coin.
- Recording money paid or returned on an exchange.
- The Rust version.
- Switching cashier counting per cashier.

## Approaches considered

**Where the cashier counts**
- After End shift, at the till (chosen): no later sale can change the figure.
- Before End shift: quicker, but a later sale would throw it off.
- On paper, typed in by a supervisor: least work, but the app cannot show the count was blind.

**Which shift a refund belongs to**
- The original sale's shift (today's behaviour): today's drawer looks short, and closed shifts change.
- The shift that pays it out (chosen): the drawer matches. Needs a new field on refunds.

## Settings (Setup > Cash Drawer)

| Setting | Choices |
|---|---|
| Float | Amount, or None (worked out as 0) |
| Counted by | Nobody, Cashier, or Supervisor/manager |

With no float, expected cash, paid-outs, safe drops and counting all still work.

## Opening a shift

When a float is set, the person opening the shift confirms it. This includes a session
the till opens by itself. A cashier who sees a different amount calls a supervisor, who
changes it. With no float there is no prompt.

## Cashier count

1. A supervisor authorises End shift at the till, as now.
2. The cashier enters the counted total. No expected cash or variance is shown.
3. The figure is saved and locked.
4. A supervisor sees expected, counted and variance, then confirms or corrects.

- Both the cashier's figure and the confirmed figure are kept, with who and when.
- A skipped count stays pending; a supervisor can enter it later.
- After confirmation only a manager can change it.
- If a supervisor closes the shift from another screen, the till asks the cashier to
  count once any sale in progress is finished. No count box opens for the supervisor.
- Nothing printed or shown to the cashier before counting includes expected cash.

## Refunds and voids

- Every refund records the shift that paid it, including card refunds and exchanges.
- A refund made from the supervisor screen asks which open shift is paying.
- Card refunds appear on that shift's slip but do not change its drawer.
- A split sale's refund takes cash in the same proportion as the sale was paid.
- Refunds recorded before this change stay with the original sale's shift.
- A void is allowed only while the sale's shift is open. After that, use a refund.

## Office / safe refunds

A refund can be paid from the office or safe instead of a shift. It changes no drawer and no
shift's figures. Managers can always do it; supervisors when the manager turns it on in
Cashier Permissions (off to start). Reports lists them by day with a total.

## How the figures are worked out

For one shift:

- **Gross sales:** all its receipts except voided ones, including ones later refunded.
- **Refunds:** full and partial refunds paid by this shift. Exchanges are left out.
- **Net sales:** gross sales minus refunds.
- **GCT:** GCT on gross sales minus GCT on the refunded quantities.
- **Cash sales:** the cash part of all non-voided receipts.
- **Expected cash:** float + cash sales - cash refunds paid - paid-outs - safe drops.

Cash sales must now include fully refunded receipts. Today they are left out, so
changing only where refunds are counted would subtract such a refund twice.

The Reports screen uses the same figures as the slip. Today its net revenue also
subtracts exchanges.

## Summary slip

Added to the summary, full and X reports:

- Cash and card sales totals.
- Refunds: receipt number, amount, reason, who authorised. Total and net sales.
- Voids: the existing list, with void time, who voided, and a total.
- Each paid-out and safe drop with its reason and who recorded it.
- Cashier's count, confirmed count and variance, once entered.
- Signature lines for cashier and supervisor.

Sales by group stays on the full report only.

## Calls I made that you have not confirmed

1. A receipt with any refund cannot be voided; refund the rest instead.
2. Any refund needs an open shift, or is paid from the office / safe (see below).
3. A cashier cannot edit the float, only confirm it or call a supervisor.
4. Shops with cash drawer tracking off today start as float None, counted by Nobody.

## Found along the way

`ui/supervisor/void_refund_tab.py` does not appear to be used. Its exchange call passes
five arguments to a function that takes four, so it would fail if it were connected.

## Left to the builder

Database field names, screen layout, slip wording, and tests.
