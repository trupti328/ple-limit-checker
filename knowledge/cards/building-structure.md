# Building loads, diaphragms, decks and members
Use when: working out dead, live, snow, wind or seismic load, or designing or checking a roof deck, diaphragm, collector, wall, beam, slab or connection.

Order of work
1. Design basis: code edition, risk category, importance factors, site class, exposure, and whether the project works in strength or allowable stress. Keep that one basis through loads, capacities and tables.
2. Follow the load path in words, from the surface to the ground. Each link in it needs a check: deck, fastener, joist, collector, wall, connection, foundation.
3. Loads for each zone and direction. Snow: balanced, drift, sliding, unbalanced. Wind: windward and leeward wall together, with the height that the roof really collects, parapets, roof uplift by zone. Seismic: weights, storey forces, then the diaphragm's own force with its lower and upper bounds.
4. Diaphragm by span and by direction: reaction, unit shear along each support line, chord force, collector force, openings and steps in plan.
5. Flexible or rigid decides how walls share the load. Rigid needs torsion, accidental eccentricity included.
6. Capacity from the product's or the code's table for the exact thickness, span, fastener pattern and side-lap spacing.
7. Combinations with every load that acts together. Uplift combinations use the smallest dead load.

Helpers
lrfd, asd, beam_udl, diaphragm, diaphragm_sag, rigid_shares, pier_stiffness, floor_force, wall_anchor_force, drift_at_step, snow_drift, punching_stress, punching_demand, interaction.

Traps
- Strength-level load compared with an allowable-stress table, or the safety factor applied twice or not at all.
- Only one direction or one wall line checked. Shear on a line is the sum of the diaphragms on both sides of it.
- Shear averaged over the full depth where an opening or a re-entrant corner leaves less.
- Deck that passes shear but not shear with uplift together, or gravity span during construction.
- Collectors and their connections, which may need overstrength forces when members do not.
- Deflection limits, which differ by what is attached.

To improve
Change fastener pattern and side-lap spacing by zone before changing the thickness. Zones have to be buildable and match the drawing.

Check before finish
Sum the reactions against the applied load in each direction. Recompute every zone in the saved table: demand, capacity, ratio, combination.
