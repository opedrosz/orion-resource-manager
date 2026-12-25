# Contributing

Start from the latest commit. Run the example and tests from the repository root.

```sh
python -B example.py
python -B -m unittest discover -s tests -v
```

For a fix, add a regression that fails before the change. Explain the observable
result and the failure mode. Include your OS and Python version. Use temporary
directories, synthetic identifiers and deterministic data. Keep tests offline.
Update both READMEs when behavior changes. Submit only material you can license
under MIT. See [SECURITY.md](SECURITY.md) for private reports.

## Português

Rode os comandos acima na raiz e inclua uma regressão que demonstre o problema.
Descreva o comportamento esperado, o sistema e a versão do Python. Use dados
sintéticos, sem rede, e mantenha os dois guias sincronizados. Envie apenas
material que você possa licenciar sob MIT.
