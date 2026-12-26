These immutable fixtures are copied from local revision 81ac1d7d for authored
metadata compatibility controls. They are never runtime-tool inputs.

- recipe_preparation_schedule.py.txt: SHA256 77566c4e94b9f1cd7e3f43c5a0fcb296e20eeb5d67950c917801814e322199cc
- resource_parse_products.py.txt: SHA256 ced894add21d6d9d8ad6ee2d52b49705322f40325f663a2b837760aae0570212

Tests execute the original Python metadata writer with authored native events,
then require current code to validate its exact old record. No Metal execution,
old application selection, or native runtime fallback is represented here.
