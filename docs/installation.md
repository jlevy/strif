# Installing uv and Python

This project uses [**uv**](https://docs.astral.sh/uv/) for Python and dependency
management, replacing traditional use of `pyenv`, `pipx`, `poetry`, and `pip`.

On macOS or Linux, if you don’t have `uv` installed:

```shell
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On macOS, if you prefer [brew](https://brew.sh/), you can install or upgrade uv with:

```shell
brew update
brew install uv
```

See [uv’s docs](https://docs.astral.sh/uv/getting-started/installation/) for more
installation methods and platforms.

Install a supported Python version (3.11+):

```shell
uv python install 3.15  # Or pick another version (3.11–3.15).
```

Python 3.10 reached end of life; `strif==3.1.0` is the last release supporting Python
3.10.

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
