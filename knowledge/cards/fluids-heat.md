# Piping, pumps, ventilation, cooling, water and tanks
Use when: sizing or checking pipe, pumps, ducts, fans, coils, cooling towers, heat exchangers, drainage, open channels, spillways, tanks or water treatment.

Order of work
1. Draw the system as nodes and links. Balance mass at each node before anything else, then energy.
2. Set the design cases: peak, minimum, one unit out of service, start-up, winter, fouled.
3. Properties at the working temperature, pressure and concentration, not at room conditions.
4. Flow, velocity, friction, fittings, static height and the required pressure at the far end. The worst path sets the pump, and it is not always the longest.
5. Put the system curve on the pump or fan curve. Check the operating point, suction head available against required with its margin, motor power, and low flow.
6. Water systems: make-up, evaporation, blowdown, cycles, scaling index, dose, discharge limits.
7. Free surface: control section, head, tailwater, freeboard, energy dissipation, and the storm or flood that the rules name.

Helpers
water, velocity, reynolds, friction, pipe_loss, heat_gpm, tower_water, fan_law, humidity_ratio, air_enthalpy, saturation_ph, lsi, ryznar, manning, rational_cfs, weir, tank_shell_1ft, gpm_velocity, gpm_for, left_after_rinse.

Traps
- Gauge against absolute pressure; suction head uses absolute.
- Volume flow at standard against actual conditions, and air density at altitude.
- Darcy against Fanning friction factor, a factor of 4.
- Nominal size used for the inside diameter.
- US and imperial gallons, tons of cooling and tonnes, and a temperature difference converted like a temperature.
- Glycol or hot water treated as cold water.
- Parallel pumps assumed to double the flow.
- Diversity applied twice, or standby units counted as capacity.

Check before finish
Mass and energy balances of the saved results close within rounding. Recompute the governing path from the deliverable's own table.
