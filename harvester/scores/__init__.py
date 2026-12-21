"""Fixtures, scores and race weekends for followed teams (private site only).

One small adapter per source (footballdata, balldontlie, jolpica); fetch.py runs
them each morning and writes data/scores.json into the private export. Live scores
are the Cloudflare function's job (cloudflare/functions/api/scores.js).
"""
