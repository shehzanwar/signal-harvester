"""Senate and executive-branch trade reports, from the filings themselves (private site only).

web.py makes the polite browser-like requests, common.py holds what the nightly catch-up
shares, senate.py reads efdsearch.senate.gov and oge.py the Office of Government Ethics.
The reports may not be used commercially (5 U.S.C. §13107), so publish.py refuses both
files for the public site.
"""
