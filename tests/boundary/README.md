# Contrast pairs (synthetic)

These 40 articles are **synthetic**: written for the prompt v17 tests, not taken from any feed.
The companies, people and events are invented, and every file says so (`"synthetic": true`).

They come in 20 pairs. In each pair one fact flips the tier (talks against a signed ceasefire,
CPI in line against well above forecast, guidance kept against guidance cut 60%, and so on).
`expected.tier` is the tier the **v17 rules** give, in the written criteria, not a verdict on the
real world. The pairs are a regression test next to `tests/golden`, not a measure of accuracy.

Run against a model (needs llama-server and the owner's GPU OK):

    python -m harvester eval --golden-set tests/boundary
    pytest tests/test_boundary.py -m slow

The report ends with "Contrast pairs (both right)". The bar for keeping v17 is 80% of pairs.
Tiers are scored on `model_tier`, the model's own choice before the second pass or the daily cap.
