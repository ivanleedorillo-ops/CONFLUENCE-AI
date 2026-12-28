# MA 20/60 strategy parity

| Rule | Historical MA 1.0.0 | Paper quote v1 | Protected bar v2 |
|---|---|---|---|
| Identity | ma_crossover | ma20-60-v1 | ma20-60-protected-v2 |
| First decision | Target state after 60 closes | Cross after 61 closes | Cross after 61 closes |
| Initial exposure | May enter on the first valid state | Flat until a cross | Flat until a cross |
| Persistence | Repeated desired position | Single pending intent | Single pending intent |
| Fill | Next open | Subsequent eligible quote | Next M15 open |
| Reversal | Switch to requested state | Open position occupies capacity | Liquidate before a permitted replacement |
| Stop or target | Suppress same state until state changes | Fresh cross required | Fresh cross required |
| Missing interval | Rolling rows follow legacy dataset rules | Reset indicators, interrupt missed quotes | Reset indicators, cancel pending, close on next eligible open |
| Restart | Reconstruct sample | Reload journal, halt uncertain recovery | Reload frozen journal and deduplicate, halt uncertain recovery |

The protected version uses the last 20 and 60 completed closes. An upward event requires previous fast minus slow at or below zero and current difference above zero. A downward event reverses both comparisons. A flat difference alone creates no event. In long-only mode a downward event can close a long without opening a short. The first 14 true ranges initialize ATR with a running mean. Later values use Wilder smoothing. Missing intervals clear both lookbacks.

Historical simulation and journaled paper replay call the same protected transition. Synthetic tests compare every event, including signal, pending state, position, entry, exit, rejection, equity and drawdown for long and short cases. The tests reopen SQLite at pending, open and closed states and resubmit identical bars. Startup recovery of an interrupted session requires reconciliation. Actual tick parity, market clock quality and production eligibility remain open.

The original candidate retains its legacy target state and fixed size. The protected strategy has a distinct version, configuration hash and explicit parent reference. The matched stop comparison uses legacy target state on both arms to isolate the stop.
