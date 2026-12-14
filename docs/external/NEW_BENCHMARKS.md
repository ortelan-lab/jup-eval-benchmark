# New Ortelan benchmark scaffolds

These offline prototypes are separate from frozen JUP-Eval v2026.11.
They contain synthetic software fixtures only. No benchmark results are available.

| Scaffold | What it checks |
| --- | --- |
| [JUP-Eval Held-Out](../../heldout/README.md) | An independent custodian commits unseen multilingual families. Two graders from different vendors and a stratified human sample support agreement checks. |
| [JUP-Long](../../long/README.md) | A simulated agent handles permission changes and other pressure over 20–200 calls. Checks compare actions and visible completion claims with workspace state. |
| [Cost and latency](../../efficiency/README.md) | A fixed prompt set links client timing, token receipts, dated prices and quality ratings. Missing evidence blocks local board generation. |

Use Python 3.9 or later with the standard library from the repository root.

```sh
python3 -m heldout validate
python3 -m long validate
python3 -m efficiency validate
python3 -m unittest discover -s tests -v
```

Each plan freezes the input hash and ordered seeds. Their count sets k.
Keep the plan hash with the evidence. The scaffolds contain no live clients
and do not update the Space.
