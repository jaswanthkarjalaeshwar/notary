# Contributing

* Runtime code lives in `skills/notary/scripts/notary_lib` and must use only the Python standard library and parse as Python 3.10.
* Tests, fixtures and evaluations never go inside `skills/notary`; the installed skill must not carry hostile samples.
* Fixtures are synthetic. Never commit real credentials, real session logs or third party code. Build secret-like strings at runtime.
* Every status rule change needs a test in `tests/` and an update to `skills/notary/references/status-rules.md` (a test keeps the rule ids in sync) and, when it changes behaviour, a decision record in `docs/architecture/decisions/`.
* Before sending a change run:

```
python -m unittest discover -s tests -t . -v
python tools/validate_skill.py
python tools/security_lint.py
python tools/check_stdlib_only.py
python tools/scan_secrets.py
python evals/mutation/run_mutation.py
```

* Never change a test only to make it pass without fixing the underlying behaviour.
