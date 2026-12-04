"""Department-scoped assistants: the same flow for every business, no industry code.

  user picks a department (asked once, remembered; "whole business" only for allowed roles)
    -> the question is read in that department's meaning (its glossary: Loans "ROI" = loan interest rate)
    -> scope check: is it about this department's data, documents and KPIs?
         yes -> answered from the department's tables (row filters enforced in SQL) and documents only
         no  -> "Sorry, I'm not trained on that. The <X> team's assistant can help."

  store.py     departments (tree), glossary terms, data scope, documents, members, current choice, roles
  profile.py   a department's effective profile (inherits glossary and documents from its parents)
  enforce.py   hard limits: every SQL table must be in scope; row filters added to the SQL itself
  assistant.py the question check and the answer (web and chat bots)
  propose.py   Marcus drafts departments from business knowledge + data dictionary (admin approves)
  api.py       /departments/*
"""
