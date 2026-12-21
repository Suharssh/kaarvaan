# 0002: Search data structure: a plain list, scored in full

* **Status:** accepted
* **Date:** 2026-11-10
* **Decision ID:** D5

## Context
Every keystroke runs a search. Budget: one frame (~16 ms) so typing never lags.
The catalog is hand-curated: 17 artists today, realistically tens to a few hundred.

## Options considered
1. **(a) Linear scan**: score every name/alias on every keystroke.
   * Pros: ~10 lines, no index to keep in sync, any scoring formula works.
   * Cons: O(names × query length × name length) per keystroke.
2. **(b)–(d) Trie / n-gram / BK-tree**: prune candidates before scoring.
   * Pros: scales to 10k+ names.
   * Cons: more code, and typo tolerance gets harder (a trie only finds prefixes).

## Evidence
`timeit`, Python 3.13, `SearchIndex.search`:

| Dataset | Query | Per keystroke |
|---|---|---|
| real catalog (17 artists, ~35 keys) | `kend` | 0.34 ms |
| real catalog | `beyonse` | 0.51 ms |
| real catalog | `tyler the creator` | 1.1 ms |
| 10,000 random 2-word names | `k` | 59 ms |
| 10,000 random 2-word names | `kend` | 114 ms |
| 10,000 random 2-word names | `kendrik lam` | 249 ms |

## Decision
We will use (a), because the real catalog is 15–50× under budget.

## Consequences
At 10k names it is 4–15× over budget, so it won't scale that far. The switch point is
roughly 700 names. If the catalog ever gets there, only `SearchIndex._candidates`
changes: return a pruned list (e.g. names sharing a character trigram with the query)
instead of every entry.

## What I learned
(Fill in.)
