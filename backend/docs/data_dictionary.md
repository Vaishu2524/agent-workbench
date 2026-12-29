# Data dictionary

## orders
One row per invoice. invoice (text, starts with C when cancelled), customer_id (text, empty for about 25% of lines: guest checkouts), country (text), invoice_date (text, 'YYYY-MM-DD HH:MM', UK time), is_cancelled (1 or 0).

## order_lines
One row per product on an invoice. invoice, sku, quantity (negative on cancelled invoices), unit_price (GBP, 0 for some free or adjustment lines).

## products
sku and description. Some codes are not products: POST (postage), DOT (dotcom postage), M (manual), D (discount), S (samples), B (bad debt), CRUK (charity), PADS, BANK CHARGES, AMAZONFEE.

## Source
UCI Online Retail dataset: all transactions of a UK online gift shop from 1 December 2010 to 9 December 2011. Many customers are wholesalers.
