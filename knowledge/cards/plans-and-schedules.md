# Procedures, sequences and schedules
Use when: writing or checking a work procedure, switching or outage sequence, construction programme, test plan, staffing or resource plan.

Order of work
1. Write down the state at the start and the state wanted at the end, for every item that changes: open or closed, energized, full, supported, locked.
2. List the constraints: what must come before what, what may never be true together, hold points, notice periods, working hours, crews, tools, weather, outage windows.
3. Build the steps. Each has one action, one doer, the item's exact tag, the expected result and how it is confirmed.
4. Walk through the steps and keep the state after each one. At every step test the never-together rules, the supply to loads that must stay on, and the way back.
5. For a schedule, compute it with code from durations and links, calendar included. Then level crews and equipment.
6. Add what to do when a step fails: stop, make safe, who to call, where to start again.

Helpers
schedule, double_booked, best_feasible.

Traps
- Calendar days against working days, and a finish at the end of a day against the start of the next.
- Lags and links other than finish to start left out. The critical path changes with them.
- A crew, crane or permit holder in two places at once.
- Isolation proved at the wrong point, or earths left on, or removed in the wrong order.
- Steps that depend on approval not yet given. Put in a hold point with who releases it.
- Time to cure, cool, drain, charge or test left out.
- Tags that differ from the drawing.

To improve
Shorten only the critical path. After each change work it out again, because another path may take over.

Check before finish
Replay the saved sequence by program from the start state: each precondition holds, no rule is broken on the way, and the end state is right. For a schedule, recompute the dates from the saved links.
