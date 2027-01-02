# Power cables, conduits and protection
Use when: sizing or checking cables, feeders, raceways, duct banks, cable pulls, transformers, breakers, voltage drop or fault current.

Order of work
1. Make one table of circuits from the schedule: load, voltage, phases, power factor, length, route, ambient, grouping, number of runs, conductor, insulation, ends.
2. Design current first, with the factor for continuous load only where the project's code asks for it, and only once.
3. Ampacity from the named table, then ambient, grouping, soil and depth factors. Compare separately with the terminal rating: the lower governs.
4. Protection: the device must carry the load and protect the cable. Then earthing conductor and neutral.
5. Voltage drop with resistance and reactance at working temperature, for the whole path from the source. Starting motors need their own check.
6. Fault level at each board against its rating; cable short-time withstand against the clearing time.
7. Raceway: fill, jam ratio, bends between pull points, tension and sidewall pressure in both pulling directions.

Helpers
ampacity, terminal_ampacity, ambient_factor, bundle_factor, amps, voltage_drop, transformer_fault, fault_at_end, source_z_pct, next_ocpd, generator_dip, conduit_fill, jam_ratio, pull, pull_both, sidewall, buried_rise.

Traps
- Line-to-line against line-to-neutral voltage, and one-way against loop length. Three phase uses the square root of 3, single phase 2.
- Parallel runs: each has the same length and size, each is derated for the whole group, and the smallest allowed parallel size applies.
- Aluminium taken from a copper column, or the 90 degree column used at 75 degree terminals.
- Kilofeet, feet and metres mixed between catalogue and schedule.
- A conduit that passes on fill but fails on jamming or tension.
- The next standard size up is allowed for a device only under the code's own conditions.

To improve
Search size, runs, metal and raceway together. Compare total installed cost in the project's own prices, losses included when the task counts them. The cheapest cable alone is often not the cheapest circuit.

Check before finish
Recompute every row of the saved schedule from its own inputs, and test every circuit, not a sample.
