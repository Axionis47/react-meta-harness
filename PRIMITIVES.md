# Kernel primitives and schedule changes

The kernel is the software that reads the inventory, checks actions and verifies each change. A **primitive** is one operation that the kernel provides.

The kernel defines 28 primitives. The meta-harness has a separate list of five changes it can make to a schedule. The inventory test used only one of those changes, `split`.

## Queries on observed data

These 19 primitives read data from the current observation. A query cannot change the inventory or call a tool.

| Function | Primitives | What they do |
| --- | --- | --- |
| Find records | `lookup`, `resolve`, `select` | Find records of a type, identify one record or read a field. |
| Test conditions | `filter`, `compare`, `exists` | Keep matching records, compare values or check for a field or a match. |
| Follow relationships | `join`, `traverse` | Match records by field value or follow a link between records. |
| Combine sets | `union`, `intersection`, `difference` | Find all identifiers, common identifiers or identifiers in the first set only. |
| Summarize records | `count`, `sum`, `min`, `max`, `group_by` | Count records, calculate a total, find an extreme value or group records by a field. |
| Combine conditions | `and`, `or`, `not` | Require all conditions, require at least one condition or reverse a condition. |

The two inventory checks use five of these primitives. For example, the cold storage check uses this expression from the [task configuration](warehouse.json).

```json
["exists", ["filter", ["lookup", "Item"],
  ["and", ["compare", "zone", "eq", "cold"],
          ["compare", "requested", "eq", true],
          ["compare", "stock", "eq", 1]]]]
```

The check passes if a requested item in cold storage has one unit in stock. A separate final check compares all eight inventory records with the expected inventory.

## Operations during a run

The other nine primitives control a run. The table describes the available interface. The software can also call the underlying functions directly.

| Primitive | Function |
| --- | --- |
| `observe` | Read the current state and assign a revision to it. |
| `diff` | List changes between the two most recent observations. |
| `invalidate` | Discard the current observations. |
| `applicable` | Check whether the software can run a proposed action in the current state. |
| `execute` | Read the state again, check permission, run the action and verify the result. |
| `verify` | Return the result of the last verification, if available. |
| `mcp` | Find tools, inspect their inputs or read data through the Model Context Protocol (MCP). |
| `react` | Run the loops in the specified order. |
| `evaluate` | Check the goals and the conditions that must stay true. |

The simulated server supplied two tools. `shop:inventory` read the table. `shop:replenish` added one unit to an item. A stock rule prevented an update above one unit. The software checked the predicted inventory before each write and read the inventory again after the write.
