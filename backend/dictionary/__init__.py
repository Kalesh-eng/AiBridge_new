"""Data dictionary: what every table and column means, learned from the data itself.

  profile.py     column statistics straight from the source (counts, nulls, distinct values, ranges)
  classify.py    meaning of each column (key, measure, category, date…), table roles, relationships
  categories.py  valid values per category column and fixes for spelling/case variants
  describe.py    plain-language descriptions written by the AI, using the client's business knowledge
  store.py       dd_tables, dd_columns, dd_value_maps (PG_* database, next to the agent tables)
  standardise.py applies approved value fixes in staging before the warehouse load
  api.py         /dictionary/* endpoints

Nothing here knows a business domain: everything is derived from each client's own schema,
values and business knowledge, and every human edit is kept across rebuilds.
"""


def standardise_staging(*args, **kwargs):
    from .standardise import standardise_staging as _run
    return _run(*args, **kwargs)
