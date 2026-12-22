"""House members' stock trades from the House Clerk's own filings (private site only).

index.py reads the yearly disclosure index, pdf.py turns a typed periodic transaction
report into lines, fetch.py runs the nightly catch-up and writes data/house_trades.json
into the private export. The reports may not be used commercially (5 U.S.C. §13107), so
publish.py refuses the file for the public site.
"""
