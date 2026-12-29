# Metric definitions

## Revenue
Net revenue is quantity times unit price, summed over all order lines, in pounds sterling (GBP). Keep cancelled invoices (orders.is_cancelled = 1) in the sum: their lines have negative quantities and undo an earlier sale, so leaving them out would count sales that were reversed. Top countries and best months are ranked by net revenue.

## Units sold and best-selling products
Net units sold is the sum of order_lines.quantity over all lines, so cancelled lines are subtracted. Best-selling products are ranked by net units, grouped by products.description. Leave out lines with unit_price = 0 and codes that are not products: POST, DOT, M, D, S, B, CRUK, PADS, BANK CHARGES, AMAZONFEE.

## Monthly revenue
Monthly revenue groups net revenue by strftime('%Y-%m', orders.invoice_date). The data starts on 1 December 2010 and stops on 9 December 2011, so December 2011 is a partial month and should not be compared with full months.

## Cancellation rate
Cancellation rate is the share of invoices that are cancelled: cancelled invoices divided by all invoices, as a percentage. A cancelled invoice has an invoice number starting with C and is_cancelled = 1.

## Average order value
Average order value (AOV) is net revenue divided by the number of invoices that are not cancelled.

## Repeat customer rate
Repeat customer rate is the share of customers with a customer_id who placed two or more invoices that are not cancelled. Rows with no customer_id are guest checkouts and are left out.
