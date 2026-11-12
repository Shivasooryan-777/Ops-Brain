"""Settings for the legacy cleaning pipeline."""

# Two seller names are "candidates" for being the same seller when their
# similarity score (0 to 100, from rapidfuzz fuzz.ratio) is at least this value.
# A candidate is never merged on the name alone: see sellers.py.
NAME_SIMILARITY_CANDIDATE = 85.0

# The only date formats a source may declare in source_manifest.json.
# Anything else stops the pipeline (we never guess how to read a date).
FORMAT_DATE_TIME = "%d-%m-%Y %H:%M"  # for example 03-04-2018 14:05
FORMAT_DATE_ONLY = "%d/%m/%Y"  # for example 03/04/2018
SUPPORTED_DATE_FORMATS = (FORMAT_DATE_TIME, FORMAT_DATE_ONLY)
