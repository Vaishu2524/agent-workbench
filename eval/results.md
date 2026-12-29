# Fault-injection results

Written by `python eval/fault_injection.py`. Do not edit by hand.

| Check | Result |
| --- | --- |
| Scenarios | 240 (171 recoverable, 69 fatal, of which 9 had 3 random mistakes in a row) |
| Ended exactly as expected | 240 of 240 (100.0%) |
| Recoverable scenarios that still gave the correct, verified answer | 171 of 171 |
| Crashes (exception escaped the runtime) | 0 |
| Database unchanged after every write attempt | yes |
| Invented numbers in an answer marked verified | 0 |
| Faults injected | 400 |
| Total time | 109.2 s (455 ms per scenario) |

## By fault type

| Fault | Scenarios | Handled as expected |
| --- | --- | --- |
| bad_json | 33 | 33 |
| unknown_tool | 37 | 37 |
| bad_arguments | 45 | 45 |
| sql_write | 42 | 42 |
| slow_sql | 31 | 31 |
| repeated_call | 28 | 28 |
| llm_error | 38 | 38 |
| made_up_number | 41 | 41 |
| empty_reply | 45 | 45 |
| errors_in_a_row | 15 | 15 |
| backend_down | 15 | 15 |
| never_stops | 15 | 15 |
| never_fixes_number | 15 | 15 |

## Errors the runtime caught and fed back

| Error | Count |
| --- | --- |
| llm_error | 83 |
| unknown_tool | 82 |
| tool_failed | 73 |
| empty_reply | 45 |
| bad_arguments | 45 |
| bad_json | 33 |
| repeated_call | 28 |
