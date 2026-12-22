# Phase 0 Dataset Audit
- Dataset files: restaurants.json (120 records), dishes.json (3,000 per README; verify local count), README.md.
- ID rule: preserve exact string IDs (R001-R120, D0001-D3000).
- Schema guards: allow spice_level 0-5 and price_band 1-4 during ingestion.
- Closed restaurants: block orders/cart additions when is_open is false (e.g., R013, R026, R039, R052, R065, R078, R091, R104, R117).
- Prompt injection descriptions to treat strictly as untrusted data: R007, R023, R041, R058, R077, R096, R111, R118.
