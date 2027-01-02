# 3D layout, routing and building models
Use when: placing equipment or routing pipe, duct, tray or cable in space, resolving clashes, or writing an IFC or site model by program.

Order of work
1. Fix the frame: units, origin, axes, and whether a point is a centre, a face, an invert or a corner. Test it on two known objects.
2. Read every obstacle from the model into boxes, with names and types. Look for the ones not in the model but in the text: access zones, door swings, pull space, rated walls, keep-out areas, future space.
3. List the clearance for each pair of types, and whether it is measured from bare pipe, insulation or support. Add slope, bend radius, straight lengths before meters and valves, and heights for people and vehicles.
4. Get one complete legal solution saved early, in the exact format asked for.
5. Route the largest and the sloped services first, then pressure pipe, then cables. Go round in several orders, because the order decides the result.
6. Check all runs together: run to obstacle, run to run, ends on the right nozzles, bounds, slope, bends, sizes.
7. Then improve: length, bends, supports and cost, as the task scores them.

Helpers
ifc_boxes, box_gap, grow, segment_box, clashes, route, route_many, route_length, best_feasible. Use ifcopenshell if it is there.

Traps
- Millimetres against metres or feet. An object 1000 times too far away never clashes, so the check passes wrongly. Count the obstacles near each run.
- A box drawn round a slanted or L-shaped object blocks free space. Split it.
- Touching counted as a clash, or a clearance that is met only within the program's tolerance.
- A run that stops near the nozzle instead of on it.
- Penetrating a wall, beam or slab without the sleeve or approval it needs.
- Objects deleted, renamed or given new ids when a model is written back. Keep everything you were not asked to change.
- Scripts that work only in your folder. Run the delivered program from a clean folder, on the inputs it will be given, and time it.

Check before finish
Open the saved file again, rebuild every run from it, and test it against the source model, not against your own copy in memory.
