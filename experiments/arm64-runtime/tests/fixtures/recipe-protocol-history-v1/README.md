These files are original Git blobs, retrieved with `git show` from the full
commits recorded in `af0a83df.json` and `f43bf313.json`. Each manifest records
the complete PSO scheduling tool identities in that commit. The loader pins
both manifest bytes and the executed source bytes.

The af0a recipient replays extraction of recipe admission from the real old
queue readers already frozen in `../recipe-admission-v1`. The f43 recipient
and prepare source replay additive batch observation against the real old
sources in `../selected-batch-v1`. Their `__file__` points at these original
fixture files, never at current production code.

Commit 8970640f introduced normal native compilation domains and changed the
prepare/context contract. Current code does not authorize those earlier queue
and runner migrations. Separate tests assert rejection while retaining old
SQLite records, then exercise today's normal-domain and undeclared legacy
contexts through the current recipe reader. No production hash aliases are
added. GPU payloads in these tests are authored fixtures, not real Metal
compilation or runtime-import evidence.
