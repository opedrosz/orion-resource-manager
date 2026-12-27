# Contributing

Use CPython 3.11–3.13. Install the project and run the example and tests from
the repository root.

```sh
python -m pip install .
python -B example.py
python -B -m unittest discover -s tests -v
```

For a fix, add a regression that fails before the change. Explain the observable
result and the failure mode. Include your OS and Python version. Use temporary
directories, synthetic identifiers and deterministic data. Keep tests offline.
Update both READMEs when behavior changes. Do not claim coverage or platform
validation unless you measured it. Submit only material you can license under
MIT. See [SECURITY.md](SECURITY.md) for private reports.

## Português

Use CPython 3.11–3.13, instale o projeto e rode os comandos acima na raiz.
Inclua uma regressão que demonstre o problema, descreva o comportamento esperado,
o sistema e a versão do Python. Use dados sintéticos, sem rede, e mantenha os
dois guias sincronizados. Não declare cobertura ou plataforma validada sem
medição. Envie apenas material que você possa licenciar sob MIT.
