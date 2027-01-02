# Cost comparison, estimate check and choice between options
Use when: comparing options, working out life-cycle cost or present value, checking an estimate or bid, or finding the cheapest design that complies.

Order of work
1. Write down the basis: study period, base date, currency, tax, real or nominal rate, escalation for each kind of cost, when payments fall, salvage value.
2. Screen first. An option that breaks one hard requirement is out, whatever it costs. Keep it in the table with the reason.
3. List the cost items once for all options, so that each has the same scope: supply, installation, civil work, controls, energy, water, chemicals, maintenance, replacement, downtime, disposal.
4. Quantities from the drawings or the calculation, unit prices from the named source, then factors in the order the method gives.
5. Energy from the load profile hour by hour or bin by bin, with part-load efficiency. Full load times hours is rarely right.
6. Discount, add up, rank. Then change the few inputs that matter and see whether the ranking holds.
7. For an estimate check, rebuild each line: quantity, unit, rate, product, subtotal, markup, total. Rank the errors by money.

Helpers
present_value, single_pv, upv, best_feasible, grid, fan_law, remaining_life.

Traps
- Real rate with escalated prices, or nominal rate with constant prices.
- First-year cost taken at year 0 in one option and year 1 in another.
- Replacement in the last year, or salvage for life left over, forgotten.
- Markup on markup, or contingency counted twice.
- Units in rates: per foot, per 100 feet, per 1000 feet; per kW against per kWh; demand charge by month.
- Options compared at different capacity, redundancy or reliability.
- The cheapest option chosen though its margin disappears with rounding.

Check before finish
Recompute totals from the saved table's own lines. State the winner, the difference in money and per cent, and the input that would change the choice.
