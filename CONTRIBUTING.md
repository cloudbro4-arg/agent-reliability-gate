# Contributing

ARG is licensed under [Apache-2.0](LICENSE). By sending a pull request you agree that your contribution is licensed under the same terms (section 5 of the license).

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Setup
```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.lock      # Windows: .venv/Scripts/python
.venv/bin/python -m pip install --no-deps -e .
cd frontend && npm ci && npm test && npm run build
```
The backend test suite is not part of this repository; maintainers run it before merging. CI checks installation, syntax, the Helm chart, the quickstart and the frontend.

## Pull requests
- Tests run on GitHub-hosted runners. A maintainer has to approve workflow runs from outside contributors.
- Pull requests from forks get no secrets, so model-based checks are reported as `not_run` and the result is in the job summary instead of a comment.

## Rules
- Keep LiteLLM, Langfuse and DeepEval behind adapters; import them nowhere else.
- Never put keys, tokens, DB dumps, kubeconfig or customer data in the repository, docs, logs or telemetry.
- Put the reason for each meaningful change in the commit message or pull request, and say what was **not** verified.
- Claude-assisted commits carry a `Co-Authored-By` trailer. Labels and scores produced by a model are provisional until a human confirms them.
