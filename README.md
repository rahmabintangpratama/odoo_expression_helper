# Odoo Expression Helper

Odoo Expression Helper is a small, focused tool that converts Python‑like boolean expressions into Odoo‑compatible condition lists you can use in XML, for example in `attrs` (e.g. `{'invisible': [...]}`, `{'required': [...]}`) or `domain` attributes.

The goal is to make it easier and safer to write complex conditions without manually juggling `&`, `|`, and nested tuples.

---

## Features

- **Python‑like input syntax**

  Write expressions using:

  - `and`, `or`
  - Comparison operators: `==`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not in`
  - Literals: strings, numbers, booleans, lists, tuples
  - Parentheses for grouping

- **Odoo‑style output**

  Converts expressions into a flat list structure compatible with Odoo, for example:

  ```python
  state == 'draft' and amount_total > 0 and partner_id != False and company_id == 1