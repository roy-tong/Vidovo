# Vidovo 1.12.2

Vidovo 1.12.2 adds the six-layer panoramic highlight engine (`agent360.highlight`) and the `vidovo highlight` CLI.

The engine separates Event, Highlight and Shot: event understanding, highlight evaluation, viewpoint planning, camera directing, editing and critic each keep their own contracts. Automatic results are `INFERRED` planning evidence; they do not become editorial acceptance, NLE host verification or human Gold Set evidence.

Entry points:

```bash
vidovo highlight demo --output /tmp/highlight-demo.json
vidovo highlight discover GRAPH.json SIGNALS.json --scene ski --goal action --edit-goal sports_reel
```

The existing interop evidence remains scoped as before: CapCut 9.9.0 is verified on a 24-frame, ~1-second minimal project; 128 cross-NLE conversions used `--allow-approximate --allow-bake` and zero crashes, which is execution stability, not lossless conversion. Premiere/Resolve live host verification, real 10-minute/1-hour footage, GPU/Studio comparison, dual-reviewer Gold Set and commercial release approval remain external gates.

Verification: the `uep` and `360-agent` pytest roots pass; schema namespaces use the registered Vidovo contracts.
