# Examples

| File | Purpose |
|---|---|
| `push_config.example.json` | Safe local sandbox push config (`127.0.0.1:8766`) |
| `push_config.prod.example.json` | Template for a user-supplied target (placeholder host/token; **no real host**) |
| `push_target.example.json` | Target block format (base/token/key profile/time anchor) |
| `request.capture.example.json` | Redacted capture sample showing the expected JSON shape (placeholder token/ids) |
| `campus_xc_fence.geojson` | Campus OSM scene fence polygon |
| `campus_xc_README.md` | Notes on the campus scene data |

Usage:

```bash
yunzhi-workbench push --config examples/push_config.example.json --bundle session_bundle_1.json --check
yunzhi-workbench run --offline --fence-geojson examples/campus_xc_fence.geojson --osm-xml src/yunzhi_workbench/assets/osm_big.xml --seed 1
```

Never put real access tokens or production hosts in files tracked by git.
